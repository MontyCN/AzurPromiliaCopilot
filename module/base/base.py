from alasio.base.base import ModuleBase as AlasioModuleBase
from alasio.base.image.color import color_similarity_2d, get_color
from alasio.base.image.imfile import crop
from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from module.base.button import ClickButton, get_button
from module.config.config import Config
from module.device.device import Device


class ModuleBase(AlasioModuleBase):
    """
    Base of every task module: the device, the config, and the image helpers
    every state loop is written with.

        for _ in self.loop():
            if self.appear(PAGE_CHECK):
                break
            if self.appear_then_click(SOME_BUTTON, interval=2):
                continue
    """
    config: Config
    device: Device

    def __init__(self, config, device=None, task=''):
        super().__init__(config=config, device=device, task=task)
        self.interval_timer = {}

    """
    Loop
    """

    @cached_property
    def _loop_timeouts(self):
        """
        Returns:
            list[Timer]: Of the loops that run, the innermost last
        """
        return []

    def loop(self, **kwargs):
        """
        Differences from upstream: loop_timeouts_reset() reaches the timeout of every loop that runs
        """
        timeout = None
        try:
            for state in super().loop(**kwargs):
                if timeout is None and state.timeout is not None:
                    timeout = state.timeout
                    self._loop_timeouts.append(timeout)
                yield state
        finally:
            if timeout is not None:
                # by identity, two timers may be equal
                self._loop_timeouts[:] = [timer for timer in self._loop_timeouts if timer is not timeout]

    def loop_timeouts_reset(self):
        """
        Something of its own came up in the middle of a task, e.g. the guide of a first visit: the loops start their
        time anew. Only for what ends by itself
        """
        for timer in self._loop_timeouts:
            timer.reset()

    """
    Interval
    """

    def get_interval_timer(self, button, interval=5, renew=False) -> Timer:
        name = str(get_button(button))
        try:
            timer = self.interval_timer[name]
            if renew and timer.limit != interval:
                timer = Timer(interval)
                self.interval_timer[name] = timer
            return timer
        except KeyError:
            timer = Timer(interval)
            self.interval_timer[name] = timer
            return timer

    def interval_reset(self, button, interval=5):
        if isinstance(button, (list, tuple)) and not isinstance(button, ClickButton):
            for b in button:
                self.interval_reset(b, interval)
            return
        self.get_interval_timer(button, interval=interval).reset()

    def interval_clear(self, button, interval=5):
        if isinstance(button, (list, tuple)) and not isinstance(button, ClickButton):
            for b in button:
                self.interval_clear(b, interval)
            return
        self.get_interval_timer(button, interval=interval).clear()

    def interval_is_reached(self, button, interval=5):
        """
        Returns:
            bool: If `interval` seconds passed since the button was last clicked (SRC module/base/base.py:438)
        """
        return self.get_interval_timer(button, interval=interval, renew=True).reached()

    def click_interval(self, button, interval=5):
        """
        Click a button at most once every `interval` seconds. For a button found by code rather than by
        appear(): a row of a list, an OCR result, a computed area; appear_then_click() does this for an asset.
        SRC writes it out: `if self.interval_is_reached(b): self.device.click(b); self.interval_reset(b)`.

            if row is not None:
                self.click_interval(row, interval=2)
                continue

        Args:
            button (Asset | Button | ClickButton):
            interval (int, float):

        Returns:
            bool: If clicked
        """
        if not self.interval_is_reached(button, interval=interval):
            return False
        self.device.click(button)
        self.interval_reset(button, interval=interval)
        return True

    """
    Appear
    """

    def appear(self, button, interval=0, similarity=None):
        """
        Args:
            button (Asset | Button):
            interval (int, float): Interval between two active events.
            similarity (float): 0 to 1, None for the similarity of the asset

        Returns:
            bool:

        Examples:
            Image detection:
            ```
            self.device.screenshot()
            self.appear(Button(area=(...), color=(...), button=(...))
            ```
        """
        button = get_button(button)
        self.device.stuck_record_add(button)

        if interval and not self.get_interval_timer(button, interval=interval, renew=True).reached():
            return False

        appear = bool(button.match(self.device.image, similarity=similarity))

        if appear and interval:
            self.get_interval_timer(button, interval=interval).reset()
        return appear

    def appear_then_click(self, button, interval=5, similarity=None):
        button = get_button(button)
        appear = self.appear(button, interval=interval, similarity=similarity)
        if appear:
            self.device.click(button)
        return appear

    def match_template(self, button, interval=0, similarity=None):
        """
        Like appear() but ignores the color, for a button that keeps its shape
        while its color changes (selected / disabled / animated glow)
        """
        button = get_button(button)
        self.device.stuck_record_add(button)

        if interval and not self.get_interval_timer(button, interval=interval, renew=True).reached():
            return False

        appear = bool(button.match_template(self.device.image, similarity=similarity))

        if appear and interval:
            self.get_interval_timer(button, interval=interval).reset()
        return appear

    def match_white(self, button, interval=0, similarity=None, threshold=215):
        """
        Like appear() but compares the shape of the white glyph only, for a white icon
        drawn over the 3D scene: its background changes with the place and the time of day

        Args:
            button (Asset | Button):
            interval (int, float):
            similarity (float): 0 to 1, None for the similarity of the asset
            threshold (int): A pixel is white if all of its channels reach this
        """
        button = get_button(button)
        self.device.stuck_record_add(button)

        if interval and not self.get_interval_timer(button, interval=interval, renew=True).reached():
            return False

        appear = bool(button.match_template_white(self.device.image, similarity=similarity, threshold=threshold))

        if appear and interval:
            self.get_interval_timer(button, interval=interval).reset()
        return appear

    def match_color(self, button, interval=0, threshold=10):
        """
        Compare the average color of the asset area only

        Args:
            button (Asset | Button):
            interval (int, float):
            threshold (int): 0 to 255, smaller means more similar
        """
        button = get_button(button)
        self.device.stuck_record_add(button)

        if interval and not self.get_interval_timer(button, interval=interval, renew=True).reached():
            return False

        appear = bool(button.match_color(self.device.image, colordiff=threshold))

        if appear and interval:
            self.get_interval_timer(button, interval=interval).reset()
        return appear

    def match_multi(self, button, similarity=None, search='full'):
        """
        Find every place a template appears

        Returns:
            list[ClickButton]: From top to bottom
        """
        return get_button(button).match_multi(self.device.image, similarity=similarity, search=search)

    """
    Wait
    """

    def wait_until_stable(self, button, timer=None, timeout=None):
        """
        A terrible method, don't rely too much on it.
        Wait until the image in the area of `button` stops changing.
        """
        button = get_button(button)
        if timer is None:
            timer = Timer(0.3, count=1)
        if timeout is None:
            timeout = Timer(5, count=10)
        logger.info(f'Wait until stable: {button}')
        prev_image = self.image_crop(button)
        timer.reset()
        timeout.reset()
        while 1:
            self.device.screenshot()

            if timeout.reached():
                logger.warning(f'wait_until_stable({button}) timeout')
                break

            image = self.image_crop(button)
            if match_image(image, prev_image):
                if timer.reached():
                    logger.info(f'{button} stabled')
                    break
            else:
                prev_image = image
                timer.reset()

    """
    Image
    """

    def image_crop(self, button, copy=True):
        """
        Extract the area from the screenshot.

        Args:
            button (Asset | Button | ClickButton | tuple): An area (x1, y1, x2, y2) or anything with `.area`
            copy (bool):
        """
        if isinstance(button, tuple):
            return crop(self.device.image, button, copy=copy)
        return crop(self.device.image, get_button(button).area, copy=copy)

    def image_color(self, button):
        """
        Average color of the area

        Returns:
            tuple[float, float, float]: (r, g, b)
        """
        area = button if isinstance(button, tuple) else get_button(button).area
        return get_color(self.device.image, area)

    def image_color_count(self, button, color, threshold=221, count=50):
        """
        Args:
            button (Asset | Button | tuple): An area or anything with `.area`
            color (tuple): RGB.
            threshold: 255 means colors are the same, the lower the worse.
            count (int): Pixels count.

        Returns:
            bool:
        """
        image = self.image_crop(button, copy=False)
        mask = color_similarity_2d(image, color=color)
        return int((mask > threshold).sum()) > count


def match_image(image, template, similarity=0.85):
    import cv2
    if image.shape != template.shape:
        return False
    res = cv2.matchTemplate(image, template, cv2.TM_CCOEFF_NORMED)
    _, sim, _, _ = cv2.minMaxLoc(res)
    return sim > similarity
