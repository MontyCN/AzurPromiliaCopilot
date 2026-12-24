import collections
import itertools
import os
import traceback

from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from module.base.button import get_button
from module.device.app_control import AppControl
from module.device.control import Control
from module.device.screenshot import Screenshot
from module.exception import GameNotRunningError, GameStuckError, GameTooManyClickError


def show_function_call():
    """
    Log the call stack, so a stuck report tells which state loop was waiting
    """
    stack = traceback.extract_stack()[:-2]
    rows = []
    for filename, line, function, _ in stack:
        filename = os.path.basename(filename)
        rows.append((filename, f'L{line}', function if function.startswith('<') else f'{function}()'))
    width_file = max(len(row[0]) for row in rows)
    width_line = max(len(row[1]) for row in rows)
    text = ''.join(f'\n{file.rjust(width_file)} {line.rjust(width_line)} {func}' for file, line, func in rows)
    logger.info('Function calls:' + text)


# Clicks that take a dialog 提示 away
DIALOG_CLICKS = ('POPUP_CONFIRM', 'POPUP_CANCEL', 'POPUP_CLOSE')


class StuckAndClickMixin:
    """
    Stuck-wait and repeated-click guards shared by Android ADB Device and CloudWebDevice.
    """
    detect_record = set()
    _detect_assets = {}
    click_record = collections.deque(maxlen=30)
    stuck_timer = Timer(60, count=60).start()
    stuck_timer_long = Timer(300, count=300).start()
    # Buttons the game legitimately keeps on screen for a long time (loading, combat)
    stuck_long_wait_list = ['LOGIN_LOADING', 'COMBAT_AUTO_ON', 'COMBAT_PAUSE', 'RESOURCE_DOWNLOADING']

    @property
    def frame_time(self):
        """
        Returns:
            float | None: time.time() when the picture of the last screenshot came from the game, None if the device
                does not know it
        """
        return None

    @cached_property
    def dialog_deque(self):
        """
        Screenshots of the last dialogs a task clicked away, nobody read what they said: Scheduler looks at them for a
        report of the game after each task

        Returns:
            deque[np.ndarray]:
        """
        return collections.deque(maxlen=8)

    def dialog_record_add(self, button):
        name = str(button if isinstance(button, str) else get_button(button))
        if name not in DIALOG_CLICKS and name != 'KEY_BACK':
            return
        image = getattr(self, 'image', None)
        if name == 'KEY_BACK' and image is not None:
            from tasks.base.rescue import is_dialog
            if not is_dialog(image):
                return
        if image is not None and not any(image is last for last in self.dialog_deque):
            self.dialog_deque.append(image)

    def on_task_switch(self):
        self.stuck_record_clear()
        self.click_record_clear()

    def stuck_record_add(self, button):
        name = str(button)
        self.detect_record.add(name)
        if hasattr(button, 'templates'):
            if not isinstance(getattr(self, '_detect_assets', None), dict) or '_detect_assets' not in self.__dict__:
                self._detect_assets = {}
            self._detect_assets[name] = button

    def stuck_record_clear(self):
        self.detect_record = set()
        self._detect_assets = {}
        self.stuck_timer.reset()
        self.stuck_timer_long.reset()

    def _log_near_miss_templates(self):
        """Log best template similarity for watched Assets on `Wait too long` to diagnose graphics/DPI mismatches."""
        img = getattr(self, 'image', None)
        assets = getattr(self, '_detect_assets', None)
        if img is None or not assets or not hasattr(img, 'ndim') or img.ndim != 3:
            return
        try:
            import cv2
            import numpy as np
            from alasio.base.image.color import rgb2luma

            near_misses = []
            for name, asset in sorted(assets.items()):
                best_sim = -1.0
                best_cdiff = 999.0
                for tmpl in getattr(asset, 'templates', ()):
                    t_img = getattr(tmpl, 'image', None)
                    t_luma = getattr(tmpl, 'image_luma', None)
                    if t_img is None or t_luma is None:
                        continue
                    raw_search = getattr(tmpl, 'search', None)
                    if raw_search is None and hasattr(tmpl, 'get_search'):
                        raw_search = tmpl.get_search(getattr(asset, 'search', None))
                    if raw_search is None:
                        continue
                    sx1, sy1, sx2, sy2 = raw_search
                    sx1, sy1 = max(0, int(sx1)), max(0, int(sy1))
                    sx2, sy2 = min(img.shape[1], int(sx2)), min(img.shape[0], int(sy2))
                    th, tw = t_img.shape[:2]
                    if sx2 - sx1 < tw or sy2 - sy1 < th:
                        continue
                    crop_gray = rgb2luma(img[sy1:sy2, sx1:sx2])
                    res = cv2.matchTemplate(crop_gray, t_luma, cv2.TM_CCOEFF_NORMED)
                    _, max_val, _, max_loc = cv2.minMaxLoc(res)
                    if max_val > best_sim:
                        px, py = sx1 + max_loc[0], sy1 + max_loc[1]
                        patch = img[py:py + th, px:px + tw]
                        best_sim = float(max_val)
                        best_cdiff = float(np.mean(np.abs(patch.astype(np.int16) - t_img.astype(np.int16))))
                if best_sim >= 0.55:
                    near_misses.append((best_sim, best_cdiff, name))
            if near_misses:
                near_misses.sort(reverse=True)
                summary = ', '.join(
                    f'{nm}={sim:.3f}(cdiff={cd:.1f})' for sim, cd, nm in near_misses[:6]
                )
                logger.warning(f'Watched template scores on stuck frame: {summary}')
                if any(0.68 <= sim < 0.86 for sim, _cd, _nm in near_misses):
                    logger.warning(
                        'Hint: Watched UI template scored 0.68~0.86 (near miss). Check 1280x720 landscape '
                        'resolution, disable emulator super-resolution / sharpening / color filters, use '
                        'standard DPI (240 or 320), and set in-game Graphics Quality = Performance '
                        '(画质=性能, 自适应画质=关闭) or run Tool -> GameSettings (游戏设置一键校准).'
                    )
        except Exception:
            pass

    def stuck_record_check(self):
        """
        Raises:
            GameStuckError:
            GameNotRunningError:
        """
        reached = self.stuck_timer.reached()
        reached_long = self.stuck_timer_long.reached()

        if not reached:
            return False
        if not reached_long:
            for button in self.stuck_long_wait_list:
                if button in self.detect_record:
                    return False

        show_function_call()
        logger.warning('Wait too long')
        logger.warning(f'Waiting for {self.detect_record}')
        self._log_near_miss_templates()
        self.stuck_record_clear()

        if self.app_is_running():
            raise GameStuckError('Wait too long')
        else:
            raise GameNotRunningError('Game died')

    def handle_control_check(self, button):
        self.dialog_record_add(button)
        self.stuck_record_clear()
        self.click_record_add(button)
        self.click_record_check()

    def click_record_add(self, button):
        self.click_record.append(str(button))

    def click_record_clear(self):
        self.click_record.clear()

    def click_record_remove(self, button):
        """
        Remove a button from `click_record`

        Args:
            button (Asset | Button | ClickButton | str): As clicked, or the name in the record

        Returns:
            int: Number of button removed
        """
        # The record keeps the name of the runtime button (click() takes get_button()), an Asset prints otherwise
        name = button if isinstance(button, str) else str(get_button(button))
        removed = 0
        for _ in range(self.click_record.maxlen):
            try:
                self.click_record.remove(name)
                removed += 1
            except ValueError:
                break
        return removed

    def click_record_pop(self, button):
        """
        Take the last click back if it was this button: one that is repeated in another way counts once

        Args:
            button (Asset | Button | ClickButton | str): As in click_record_remove()
        """
        name = button if isinstance(button, str) else str(get_button(button))
        if self.click_record and self.click_record[-1] == name:
            self.click_record.pop()

    def click_record_check(self):
        """
        Raises:
            GameTooManyClickError:
        """
        first15 = itertools.islice(self.click_record, 0, 15)
        count = collections.Counter(first15).most_common(2)
        if not count:
            return
        if count[0][1] >= 12:
            show_function_call()
            logger.warning(f'Too many click for a button: {count[0][0]}')
            logger.warning(f'History click: {[str(prev) for prev in self.click_record]}')
            self.click_record_clear()
            raise GameTooManyClickError(f'Too many click for a button: {count[0][0]}')
        if len(count) >= 2 and count[0][1] >= 6 and count[1][1] >= 6:
            show_function_call()
            logger.warning(f'Too many click between 2 buttons: {count[0][0]}, {count[1][0]}')
            logger.warning(f'History click: {[str(prev) for prev in self.click_record]}')
            self.click_record_clear()
            raise GameTooManyClickError(f'Too many click between 2 buttons: {count[0][0]}, {count[1][0]}')

    def disable_stuck_detection(self):
        """
        Disable stuck detection and its handler. Usually uses in semi auto and debugging.
        """
        logger.info('Disable stuck detection')

        def empty_function(*arg, **kwargs):
            return False

        self.click_record_check = empty_function
        self.stuck_record_check = empty_function


class Device(StuckAndClickMixin, Screenshot, Control, AppControl):
    is_cloud_web = False

    def __init__(self, config):
        super().__init__(config)
        self.detect_record = set()
        self.click_record = collections.deque(maxlen=30)
        self.stuck_timer = Timer(60, count=60).start()
        self.stuck_timer_long = Timer(300, count=300).start()
        self.screenshot_interval_set()
        # The package is the server, the server is the language of the game's own words:
        # every template and word read before this would be the wrong language
        _ = self.package

    def screenshot(self):
        """
        Returns:
            np.ndarray:
        """
        self.stuck_record_check()
        return super().screenshot()

    def on_idle(self):
        # Release the touch stream, the connection is rebuilt on next use
        self.maatouch_release()
        super().on_idle()

    def reconnect(self):
        self.adb_reconnect()

    def app_start(self):
        super().app_start()
        self.stuck_record_clear()
        self.click_record_clear()

    def app_stop(self):
        super().app_stop()
        self.stuck_record_clear()
        self.click_record_clear()


def create_device(config):
    """
    Instantiate the configured device backend:
    - `Game.Platform == 'cloud_web'` & `CloudGame.Provider == 'bilibili'`
      -> BilibiliCloudDevice (native Bilibili v2 + Haima HMCP protocol, no browser or ADB)
    - `Game.Platform == 'cloud_web'` -> CloudWebDevice (browser CDP, no ADB required)
    - `Game.Platform == 'android'` (default) -> Device (direct TCP ADB + MaaTouch)
    """
    if getattr(config, 'Game_Platform', 'android') == 'cloud_web':
        provider = str(getattr(config, 'CloudGame_Provider', 'official') or 'official').strip().lower()
        if provider == 'bilibili':
            from module.device.bili_cloud import BilibiliCloudDevice
            return BilibiliCloudDevice(config)
        from module.device.cloud_web import CloudWebDevice
        return CloudWebDevice(config)
    return Device(config)
