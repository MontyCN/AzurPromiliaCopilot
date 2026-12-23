"""
Offline devices for tests of state loops that need more than one screenshot.

A screenshot test of alasio.testing.screenshot holds exactly one screenshot. A loop that clicks and reads again
(a counter, a list that is dragged, a field that is typed into) needs the screen to answer: a SimDevice draws the
screen with `render()` from a state that the clicks and drags of the module under test change.

    class Counter(SimDevice):
        value = 1
        def render(self):
            return frames[self.value]
        def on_click(self, button):
            if button.name == 'USE_PLUS':
                self.value = min(self.value + 1, 2)

    def test_counter(clock):
        main = StaminaPotion(Config('template'), device=Counter(clock))
        assert main.ui_ensure_index(2, OCR_USE_QUANTITY, USE_PLUS, USE_MINUS)

The `clock` fixture (tests/conftest.py) makes time fake: each screenshot moves it on by `screenshot_cost`,
`time.sleep()` moves it on by what was asked, so Timers run out without waiting.
"""
import numpy as np

from alasio.testing.screenshot_device import ScreenshotDevice

from module.base.button import get_button


class FakeClock:
    """time.perf_counter() and time.sleep() of a test, see the `clock` fixture"""

    def __init__(self, start=1000.):
        self.now = start

    def perf_counter(self):
        return self.now

    def sleep(self, second):
        self.now += max(float(second), 0.)

    def tick(self, second):
        self.now += second


class SimDevice(ScreenshotDevice):
    """
    Attributes:
        clicks (list): Buttons clicked, a multi_click once per click
        drags (list): (p1, p2) of the drags and swipes
        records_removed (list): Names given to click_record_remove()
        texts (list): Texts typed by input_text()
        keys (list): Keys of Android pressed, 'BACK'
    """
    # Seconds a screenshot takes on the fake clock
    screenshot_cost = 0.2

    def __init__(self, clock=None):
        self.clock = clock
        self.records_removed = []
        self.texts = []
        self.keys = []
        super().__init__(self.render())

    def render(self):
        """
        Returns:
            np.ndarray: The screen of the current state, RGB 1280x720
        """
        return np.zeros((720, 1280, 3), dtype=np.uint8)

    def on_click(self, button):
        """A click on `button` (a Button or ClickButton) changes the state"""
        pass

    def on_drag(self, p1, p2):
        """A drag or a swipe from p1 to p2 changes the state"""
        pass

    def screenshot(self):
        if self.clock is not None:
            self.clock.tick(self.screenshot_cost)
        self.set_image(self.render())
        return self.image

    def click(self, button, control_check=True):
        self.clicks.append(button)
        self.on_click(get_button(button))

    def multi_click(self, button, n, interval=(0.1, 0.2)):
        for _ in range(n):
            self.click(button)

    def drag(self, p1, p2, point_random=(-10, -10, 10, 10), name='DRAG', slow=False):
        self.slow = slow
        self.drags.append((tuple(p1), tuple(p2)))
        self.on_drag(p1, p2)

    def swipe(self, p1, p2, duration=(0.1, 0.2), name='SWIPE', distance_check=True):
        self.drag(p1, p2, name=name)

    def click_record_remove(self, button):
        self.records_removed.append(button if isinstance(button, str) else str(get_button(button)))
        return 1

    def click_record_pop(self, button):
        pass

    def input_text(self, text, name='INPUT_TEXT', clear=True):
        self.texts.append(text)

    def is_ime_shown(self):
        return False

    def key_back(self, name='KEY_BACK'):
        self.keys.append('BACK')
        self.on_key_back()

    def on_key_back(self):
        """The BACK key of Android changes the state"""
        pass


class SimList(SimDevice):
    """
    A list of `rows` rows of `pitch` px seen through `view` (x1, y1, x2, y2), dragged like the game does: the
    content follows the finger and stops at both ends. Each row has its own noise, so two views never look the
    same; row `marker` is red. With `bar`, a scrollbar thumb of white pixels is drawn in that area.
    """

    def __init__(self, clock=None, view=(600, 120, 1000, 560), rows=20, pitch=80, marker=None, bar=None,
                 vertical=True, seed=1, snap=False, slop=30, click_limit=0):
        self.view = view
        self.vertical = vertical
        self.length = rows * pitch
        self.pitch = pitch
        self.offset = 0
        self.bar = bar
        # Like the activity list: a drag first loses `slop` px to the touch slop, then the list snaps to a row
        self.snap = snap
        self.slop = slop
        # Drags since the last click_record_remove() that raise, like GameTooManyClickError; 0 for no limit
        self.click_limit = click_limit
        self.pending = 0
        rng = np.random.default_rng(seed)
        width = view[2] - view[0] if vertical else view[3] - view[1]
        content = np.repeat(rng.integers(0, 200, size=(rows, 1, width // 8, 3), dtype=np.uint8), 8, axis=2)
        content = np.repeat(content, pitch, axis=1).reshape(rows * pitch, -1, 3)
        if marker is not None:
            content[marker * pitch + 10:(marker + 1) * pitch - 10] = (255, 0, 0)
        self.content = content
        super().__init__(clock)

    @property
    def view_length(self):
        x1, y1, x2, y2 = self.view
        return y2 - y1 if self.vertical else x2 - x1

    @property
    def max_offset(self):
        return self.length - self.view_length

    @property
    def position(self):
        return self.offset / self.max_offset

    def render(self):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        x1, y1, x2, y2 = self.view
        part = self.content[self.offset:self.offset + self.view_length]
        if self.vertical:
            image[y1:y2, x1:x1 + part.shape[1]] = part
        else:
            image[y1:y1 + part.shape[1], x1:x2] = part.transpose(1, 0, 2)
        if self.bar is not None:
            bx1, by1, bx2, by2 = self.bar
            total = by2 - by1
            thumb = int(total * self.view_length / self.length)
            top = by1 + int(round(self.position * (total - thumb)))
            image[top:top + thumb, bx1:bx2] = 255
        return image

    def on_drag(self, p1, p2):
        self.pending += 1
        if self.click_limit and self.pending >= self.click_limit:
            raise RuntimeError(f'Too many drags: {self.pending}')
        delta = (p2[1] - p1[1]) if self.vertical else (p2[0] - p1[0])
        if self.snap:
            delta = max(abs(delta) - self.slop, 0) * (1 if delta > 0 else -1)
        # The finger up shows the rows below
        offset = min(max(self.offset - delta, 0), self.max_offset)
        if self.snap:
            row = round(offset / self.pitch) * self.pitch
            offset = self.max_offset if self.max_offset - offset < abs(offset - row) else min(row, self.max_offset)
        self.offset = int(offset)

    def click_record_remove(self, button):
        self.pending = 0
        return super().click_record_remove(button)

    def row_in_view(self, row, pitch=80, margin=0):
        """If a row is whole in the view, `margin` px of its top and bottom may be cut"""
        return self.offset <= row * pitch + margin and (row + 1) * pitch - margin <= self.offset + self.view_length
