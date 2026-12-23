import collections
import importlib
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from alasio.base.image.imfile import image_load

from assets.freebies.asset import SHOP_DIALOG_CLOSE
from module.base.base import ModuleBase
from module.base.button import get_button
from module.config.config import Config
from module.device import control
from module.device.control import drag_wait, insert_swipe
from module.device.device import StuckAndClickMixin
from module.exception import GameStuckError
from module.ui.draggable_list import DragList, view_shift
from tasks.event.shop import EVENT_SHOP_DIALOG, EVENT_SHOP_GRID
from tasks.shop.mall import MALL_DIALOG, MALL_GRID
from tasks.shop.shiny import SHINY_DIALOG, SHINY_GRID
from tests.sim import SimDevice, SimList

VIEW = (600, 120, 1000, 560)


def module(device):
    return ModuleBase(Config('template'), device=device)


def red_in_view(main, area=VIEW):
    """The marker row of SimList is whole in view: a full line of red pixels at the top and the bottom"""
    x1, y1, x2, y2 = area
    image = main.device.image[y1:y2, x1:x2].astype(int)
    red = (image[..., 0] > 200) & (image[..., 1] < 50)
    rows = np.where(red.all(axis=1))[0]
    if len(rows) >= 60 and rows[0] > 0 and rows[-1] < (y2 - y1) - 1:
        return int(rows[0] + y1)
    return None


class TestDrag:
    def test_drag_points(self):
        rows = DragList('LIST', area=VIEW)
        for _ in range(50):
            (x1, y1), (x2, y2) = rows.drag_points(forward=True)
            assert VIEW[0] <= x1 <= VIEW[2] and VIEW[1] <= y1 <= VIEW[3]
            assert VIEW[1] <= y2 <= VIEW[3]
            # Up by 65-85 % of the height, to see the rows below
            assert 0.65 * 440 - 1 <= y1 - y2 <= 0.85 * 440 + 1
            assert x1 == x2
        (_, y1), (_, y2) = rows.drag_points(forward=False)
        assert y2 > y1

    def test_drag_area_and_vector(self):
        # A grid that only moves from a gap between two columns, by about one row
        rows = DragList('GRID', area=(60, 170, 530, 610), drag_vector=(0.5, 0.6), drag_area=(360, 250, 376, 590))
        for _ in range(50):
            (x1, y1), (x2, y2) = rows.drag_points()
            assert 360 <= x1 <= 376 and 360 <= x2 <= 376
            assert 250 <= min(y1, y2) and max(y1, y2) <= 590
            assert 0.5 * 440 - 1 <= y1 - y2 <= 0.6 * 440 + 1

    @pytest.mark.parametrize('module, name', [
        ('tasks.shop.shiny', 'SHINY_GRID'), ('tasks.shop.mall', 'MALL_GRID'), ('tasks.shop.special', 'SPECIAL_GRID'),
        ('tasks.event.shop', 'EVENT_SHOP_GRID'), ('tasks.home.seed_shop', 'SHOP_LIST'),
        ('tasks.bag.bag', 'OPTION_LIST'), ('tasks.event.page', 'EVENT_TABS')])
    @pytest.mark.parametrize('slow', [False, True])
    def test_finger_stays_in_the_gap(self, monkeypatch, module, name, slow):
        """Beside the gap are cards: a lost drag that ends on one opens it (闪亮奇珍, JP, live 12-23)"""
        rows = getattr(importlib.import_module(module), name)
        rows = getattr(rows, 'drag', rows) if not isinstance(rows, DragList) else rows
        ends = []
        monkeypatch.setattr(control, 'insert_swipe', lambda p0, p3, speed: ends.extend([p0, p3]) or [p0, p3])
        device = SimpleNamespace(touch=MagicMock())
        x1, y1, x2, y2 = rows.drag_area
        for i in range(200):
            p1, p2 = rows.drag_points(forward=bool(i % 2))
            control.Control.drag_maatouch(device, p1, p2, point_random=rows.point_random, slow=slow)
        ends = np.array(ends)
        assert (ends >= (x1, y1)).all() and (ends <= (x2, y2)).all()

    def test_horizontal(self):
        rows = DragList('STRIP', area=(100, 500, 1100, 600), direction='right')
        (x1, y1), (x2, y2) = rows.drag_points(forward=True)
        # The finger goes left to see the cells on the right
        assert x2 < x1 and y1 == y2
        with pytest.raises(ValueError):
            DragList('LIST', area=VIEW, direction='forward')

    def test_moved_and_end(self, clock):
        device = SimList(clock, view=VIEW)
        main = module(device)
        rows = DragList('LIST', area=VIEW)
        assert rows.drag(main)
        assert device.offset > 0
        # A drag that moved the list leaves the click record
        assert device.records_removed == ['LIST_DRAG']
        device.offset = 0
        main.device.screenshot()
        # At the start, a drag back does not move it and stays in the click record
        device.records_removed.clear()
        assert not rows.drag(main, forward=False)
        assert device.records_removed == []


class TestInsight:
    def test_find(self, clock):
        device = SimList(clock, view=VIEW, marker=13)
        main = module(device)
        rows = DragList('LIST', area=VIEW)
        found = rows.insight(main, find=lambda: red_in_view(main))
        assert found is not None
        # The red band of the row, 10 px inside it, is whole in view
        assert device.row_in_view(13, margin=10)
        moves = len(device.drags)
        # Found on the current screen: no drag
        assert rows.insight(main, find=lambda: red_in_view(main)) == found
        assert len(device.drags) == moves

    def test_end_of_list(self, clock):
        device = SimList(clock, view=VIEW)
        main = module(device)
        rows = DragList('LIST', area=VIEW)
        calls = 0

        def find():
            nonlocal calls
            calls += 1
            return None

        assert rows.insight(main, find=find) is None
        assert device.offset == device.max_offset
        # Stops after a drag and its slow repeat did nothing, and never re-runs find() on an unmoved view
        moving = len(device.drags) - 2
        assert moving >= 3
        assert len(device.records_removed) == moving
        assert calls == moving + 1

    def test_back_and_start(self, clock):
        device = SimList(clock, view=VIEW, marker=1)
        main = module(device)
        device.offset = device.max_offset
        main.device.screenshot()
        rows = DragList('LIST', area=VIEW)
        assert rows.insight(main, find=lambda: red_in_view(main), forward=False) is not None
        assert device.row_in_view(1, margin=10)
        rows.drag_to_start(main)
        assert device.offset == 0


class DeafList(SimList):
    """A game on a busy host: it takes only slow drags, or misses those of the numbers `lost`"""
    lost = None

    def on_drag(self, p1, p2):
        if not self.slow if self.lost is None else len(self.drags) - 1 in self.lost:
            return
        super().on_drag(p1, p2)


class TestSlow:
    @pytest.fixture
    def rows(self, monkeypatch):
        self.lines = []
        monkeypatch.setattr('module.ui.draggable_list.logger.info', self.lines.append)
        # Rows of SimList are plain and 80 px high: two views share an edge of one, or the way cannot be measured
        return DragList('LIST', area=VIEW, drag_vector=(0.65, 0.75))

    def said(self):
        return sum('missed a drag, slow' in str(line) for line in self.lines)

    def test_middle(self, clock, rows):
        device = DeafList(clock, view=VIEW)
        device.offset = 400
        main = module(device)
        main.device.screenshot()
        assert rows.drag(main)
        assert len(device.drags) == 2 and rows.is_slow()
        # The finger starts somewhere else the second time
        assert device.drags[0] != device.drags[1]
        # Slow ones from here on, and one line about it
        at = device.offset
        assert rows.drag(main)
        assert len(device.drags) == 3 and device.offset > at
        # In other lists too
        other = DragList('OTHER', area=VIEW)
        device.offset = device.max_offset
        main.device.screenshot()
        device.drags.clear()
        assert not other.drag(main)
        assert len(device.drags) == 2 and device.slow
        assert self.said() == 1

    def test_normal_again(self, clock, rows):
        device = DeafList(clock, view=VIEW)
        main = module(device)
        assert rows.drag(main) and rows.is_slow()
        clock.sleep(1700)
        assert rows.is_slow()
        # A loss of a slow drag counts from there on
        device.lost = (len(device.drags),)
        assert rows.drag(main)
        clock.sleep(1700)
        assert rows.is_slow()
        clock.sleep(110)
        device.offset = 0
        device.drags.clear()
        main.device.screenshot()
        assert rows.drag(main)
        assert len(device.drags) == 1 and not device.slow
        assert self.said() == 1 and sum('normal drags again' in str(line) for line in self.lines) == 1

    def test_picture_changed(self, clock, rows):
        """A list at its end whose picture was loaded anew: a move for the caller, no sign of a slow device"""
        device = LivelyList(clock, view=VIEW)
        main = module(device)
        main.device.screenshot()

        def on_drag(p1, p2):
            if len(device.drags) == 2:
                device.content = np.random.default_rng(9).integers(0, 200, size=device.content.shape, dtype=np.uint8)

        device.on_drag = on_drag
        assert rows.drag(main)
        assert len(device.drags) == 2 and rows.unseen == 1
        assert not rows.is_slow() and self.said() == 0

    def test_slow_one_lost(self, clock, rows):
        device = DeafList(clock, view=VIEW)
        main = module(device)
        DragList.slow.reset()
        device.lost = (0,)
        assert rows.drag(main)
        assert len(device.drags) == 2 and device.offset > 0
        assert rows.unseen == 0

    @pytest.mark.parametrize('forward', [True, False])
    def test_ends(self, clock, rows, forward):
        device = DeafList(clock, view=VIEW)
        device.offset = device.max_offset if forward else 0
        main = module(device)
        main.device.screenshot()
        # One normal, one slow, that is its end: nothing is known of the device yet
        assert not rows.drag(main, forward=forward)
        assert len(device.drags) == 2 and not rows.is_slow()
        # There and back over the whole list
        assert rows.insight(main, find=lambda: None, forward=not forward) is None
        assert device.offset == (0 if forward else device.max_offset)
        assert self.said() == 1 and rows.is_slow()

    @pytest.mark.parametrize('lost', range(12))
    def test_one_lost_anywhere(self, clock, rows, lost):
        device = DeafList(clock, view=VIEW, rows=40)
        device.lost = (lost,)
        main = module(device)
        rows.drag_to_start(main)
        assert rows.insight(main, find=lambda: None) is None
        assert device.offset == device.max_offset

    @pytest.mark.parametrize('deaf', [True, False])
    def test_one_page(self, clock, rows, deaf):
        device = (DeafList if deaf else SimList)(clock, view=VIEW, rows=6, pitch=74)
        device.length = 440
        device.content = device.content[:440]
        main = module(device)
        main.device.screenshot()
        looks = []
        assert rows.insight(main, find=lambda: looks.append(1)) is None
        assert len(device.drags) == 2 and len(looks) == 1 and not rows.is_slow()

    @pytest.mark.parametrize('known', [False, True])
    @pytest.mark.parametrize('lost', [(), (0,)])
    @pytest.mark.parametrize('cost', [0.1, 0.3, 0.7, 1.0])
    def test_late_picture(self, clock, rows, cost, lost, known):
        """The drag was taken, the picture shows it three looks later: one more would skip a view"""
        class LateList(DeafList):
            screenshot_cost = cost
            looks = ()

            def render(self):
                if not self.looks:
                    return super().render()
                shown, self.looks = self.looks[0], self.looks[1:]
                there, self.offset = self.offset, shown
                image = super().render()
                self.offset = there
                return image

            def on_drag(self, p1, p2):
                self.looks = (self.offset,) * 3
                super().on_drag(p1, p2)

        device = LateList(clock, view=VIEW)
        device.lost = lost
        if known:
            DragList.slow.reset()
        main = module(device)
        assert rows.drag(main)
        assert len(device.drags) == len(lost) + 1 and 0 < device.offset < 440

    def test_skipped_view(self, clock, rows, monkeypatch):
        # Two drags in one: nothing of the view before is left, the log tells
        warnings = []
        monkeypatch.setattr('module.ui.draggable_list.logger.warning', warnings.append)
        device = LivelyList(clock, view=VIEW)
        main = module(device)
        main.device.screenshot()
        assert rows.drag(main) and not warnings
        on_drag = device.on_drag
        device.on_drag = lambda p1, p2: (on_drag(p1, p2), on_drag(p1, p2))
        device.offset = 0
        main.device.screenshot()
        assert rows.drag(main)
        assert len(warnings) == 1 and rows.unseen == 1

    def test_move(self, clock, rows):
        device = DeafList(clock, view=VIEW, slop=0)
        main = module(device)
        rows.offset = 0
        assert rows.move(main, 700)
        assert rows.offset == device.offset and abs(rows.offset - 700) <= 40
        assert rows.move(main, 5000)
        assert rows.offset == device.offset == device.max_offset

    def test_record(self, clock, rows):
        # An end is one click in the record, whatever the number of its drags
        class Device(StuckAndClickMixin, SimList):
            click_record_remove = StuckAndClickMixin.click_record_remove
            click_record_pop = StuckAndClickMixin.click_record_pop

            def on_drag(self, p1, p2):
                self.click_record.append('LIST_DRAG')
                super().on_drag(p1, p2)

        device = Device(clock, view=VIEW)
        device.click_record = collections.deque(maxlen=30)
        device.click_record.append('TAB')
        main = module(device)
        for _ in range(3):
            assert not rows.drag(main, forward=False)
        assert list(device.click_record) == ['TAB'] + ['LIST_DRAG'] * 3
        assert rows.drag(main)
        assert list(device.click_record) == ['TAB']

    @pytest.mark.parametrize('px', [100, 370, 1000])
    def test_seconds(self, px):
        def seconds(slow):
            points = insert_swipe((100, 100), (100 + px, 100), speed=20)
            return (len(points) * drag_wait(points, slow=slow) + 280) / 1000

        assert seconds(False) < 0.85 and 0.8 < seconds(True) < 1.4
        assert seconds(True) > seconds(False) + 0.2


class LivelyList(SimList):
    """
    Pictures play in the list all the time (the buildings at work), and a drag past an end springs back a look later
    """
    playing = ()
    spring = 0

    def __init__(self, clock=None, **kwargs):
        super().__init__(clock, **kwargs)
        # Texture everywhere, like the cards of the game
        rng = np.random.default_rng(3)
        noise = np.repeat(np.repeat(rng.integers(0, 200, size=(self.length // 4, 100), dtype=np.uint8), 4, 0), 4, 1)
        self.content[:, :, :] = noise[:, :self.content.shape[1], None]
        self.set_image(self.render())

    def render(self):
        image = super().render()
        rng = np.random.default_rng(int(self.clock.now * 1000) if self.clock else 0)
        for x1, y1, x2, y2 in self.playing:
            image[y1:y2, x1:x2] = rng.integers(0, 255, size=(y2 - y1, x2 - x1, 3), dtype=np.uint8)
        if self.spring:
            x1, y1, x2, y2 = self.view
            image[y1:y2, x1:x2] = np.roll(image[y1:y2, x1:x2], -self.spring, axis=0)
            self.spring = 0
        return image

    def on_drag(self, p1, p2):
        before = self.offset
        super().on_drag(p1, p2)
        if self.offset == before:
            self.spring = 85


class CreepingList(LivelyList):
    """
    The list creeps on after the finger lifted, like the ones of the game (建筑管理, live 2026-12-23): px a look
    """
    creep = ()
    left = ()

    def render(self):
        if self.left:
            self.offset = max(0, min(self.offset + self.left[0], self.max_offset))
            self.left = self.left[1:]
        return super().render()

    def on_drag(self, p1, p2):
        SimList.on_drag(self, p1, p2)
        # On the way the finger went
        self.left = tuple(px if p1[1] > p2[1] else -px for px in self.creep)


class CardList(SimList):
    """The game takes the drags of the numbers `taps` for a tap on a card, whose dialog comes some looks later"""
    taps = ()
    late = 0
    looks = 0
    opened = False
    # On the last picture anyone took
    shown = False
    closes = True

    def __init__(self, *args, **kwargs):
        self.dialog = image_load('collection/freebies/shop_dialog_free_pack.webp')
        super().__init__(*args, **kwargs)

    def render(self):
        if self.opened and self.looks:
            self.looks -= 1
        elif self.opened:
            self.shown = True
            return self.dialog
        self.shown = False
        return super().render()

    def on_drag(self, p1, p2):
        assert not self.shown, 'a drag over an open card'
        if self.opened and not self.looks:
            # It opened after the last picture, nobody can know: the dialog takes the finger
            return
        if len(self.drags) - 1 in self.taps:
            self.opened, self.looks = True, self.late
        else:
            super().on_drag(p1, p2)

    def on_click(self, button):
        assert str(button) == 'SHOP_DIALOG_CLOSE', button
        self.opened = not self.closes


class TestTap:
    def list(self, clock, taps, late=0, offset=0):
        device = CardList(clock, view=VIEW, slop=0)
        device.taps, device.late, device.offset = taps, late, offset
        main = module(device)
        main.device.screenshot()
        return device, main, DragList('LIST', area=VIEW, drag_vector=(0.65, 0.75), close=SHOP_DIALOG_CLOSE)

    @pytest.mark.parametrize('late', [0, 1, 2, 3])
    @pytest.mark.parametrize('taps', [(0,), (0, 1)])
    def test_drag_is_done_again(self, clock, taps, late):
        device, main, rows = self.list(clock, taps, late)
        rows.offset = 0
        assert rows.drag(main)
        assert not device.opened and len(device.clicks) == len(taps) and len(device.drags) == len(taps) + 1
        # The card on screen was no view of the list
        assert rows.offset == device.offset > 0 and rows.unseen == 0 and rows.is_slow()

    @pytest.mark.parametrize('taps', [(0,), (1,), (0, 1), (2,)])
    def test_at_the_end(self, clock, taps):
        device, main, rows = self.list(clock, taps, offset=1160)
        for _ in range(2):
            assert not rows.drag(main)
        assert not device.opened and device.offset == device.max_offset and len(device.clicks) == len(taps)

    @pytest.mark.parametrize('tap', range(8))
    def test_whole_list(self, clock, tap):
        device, main, rows = self.list(clock, (tap,), late=2)
        assert rows.insight(main, find=lambda: None) is None
        assert device.offset == device.max_offset and not device.opened

    @pytest.mark.parametrize('late', [4, 5, 6])
    @pytest.mark.parametrize('offset', [0, 1160])
    def test_card_comes_after_the_wait(self, clock, late, offset):
        """on_drag() of the list fails on a finger over a card that was on screen: every drag looks first"""
        device, main, rows = self.list(clock, (0,), late=late, offset=offset)
        assert rows.drag(main) == (offset == 0)
        assert not device.opened and len(device.clicks) == 1

    def test_card_comes_after_the_end(self, clock):
        device, main, rows = self.list(clock, (1,), late=9, offset=1160)
        assert not rows.drag(main)
        # Nobody took a screenshot since it opened
        device.looks = 0
        assert device.opened
        assert not rows.drag(main) and not device.opened

    def test_other_start_after_a_tap(self, clock):
        device, main, rows = self.list(clock, (0, 1))
        assert rows.drag(main)
        assert len({p1 for p1, _ in device.drags}) == 3

    def test_does_not_close(self, clock):
        device, main, rows = self.list(clock, (0,))
        device.closes = False
        with pytest.raises(GameStuckError):
            rows.drag(main)

    @pytest.mark.parametrize('grid, buy', [
        (SHINY_GRID, SHINY_DIALOG.confirm), (MALL_GRID, MALL_DIALOG.confirm),
        (EVENT_SHOP_GRID, EVENT_SHOP_DIALOG.confirm)], ids=['shiny', 'mall', 'event'])
    def test_finger_never_on_the_buy_button(self, grid, buy):
        x1, y1, x2, y2 = grid.drag.drag_area
        a1, b1, a2, b2 = get_button(buy).button
        # An end can be anywhere in drag_area, 10 px are the margin
        assert x2 < a1 - 10 or x1 > a2 + 10 or y2 < b1 - 10 or y1 > b2 + 10

    def test_lists_of_the_shops(self):
        for grid in (SHINY_GRID, MALL_GRID, EVENT_SHOP_GRID):
            assert grid.drag.close is SHOP_DIALOG_CLOSE


class HangingList(LivelyList):
    """A drag past an end pulls the list 111 px on, it hangs there for some looks and springs back"""
    looks = 3
    hanging = 0
    pulled = 0

    def render(self):
        image = SimList.render(self)
        if self.hanging:
            self.hanging -= 1
            x1, y1, x2, y2 = self.view
            image[y1:y2, x1:x2] = np.roll(image[y1:y2, x1:x2], -self.pulled, axis=0)
            # Nothing is behind the end
            image[slice(y2 - self.pulled, y2) if self.pulled > 0 else slice(y1, y1 - self.pulled), x1:x2] = 90
        return image

    def on_drag(self, p1, p2):
        want = self.offset + p1[1] - p2[1]
        SimList.on_drag(self, p1, p2)
        if self.offset != want:
            self.hanging, self.pulled = self.looks, 111 if want > self.offset else -111


class TestPulledPastTheEnd:
    @pytest.mark.parametrize('looks', [1, 2, 3])
    @pytest.mark.parametrize('cost', [0.1, 0.3, 0.7])
    @pytest.mark.parametrize('forward', [False, True])
    @pytest.mark.parametrize('left', [0, 20])
    def test_end(self, clock, cost, looks, forward, left):
        device = HangingList(clock, view=VIEW, slop=0)
        device.screenshot_cost, device.looks = cost, looks
        end = device.max_offset if forward else 0
        device.offset = end - left if forward else left
        main = module(device)
        main.device.screenshot()
        rows = DragList('LIST', area=VIEW)
        rows.offset = device.offset
        # What is left of the list is a move, the pull is none
        assert rows.drag(main, forward=forward) == bool(left)
        assert rows.offset == end and not rows.is_slow()
        assert not rows.drag(main, forward=forward)
        assert rows.offset == end and not rows.is_slow()

    @pytest.mark.parametrize('finger', [60, 90, 150])
    def test_short_pull(self, clock, finger):
        """The last step of move() at an end: half of a short way is pull"""
        class ShortPull(HangingList):
            def on_drag(self, p1, p2):
                super().on_drag(p1, p2)
                self.pulled = round(finger * 0.53) * (1 if self.pulled > 0 else -1)

        device = ShortPull(clock, view=VIEW, slop=0)
        device.offset = device.max_offset
        main = module(device)
        main.device.screenshot()
        rows = DragList('LIST', area=VIEW)
        rows.offset = device.offset
        assert rows._drag(main, (800, 400), (800, 400 - finger)) is None
        assert rows.offset == device.max_offset

    def test_no_look_more_in_the_middle(self, clock):
        device = HangingList(clock, view=VIEW, slop=0)
        main = module(device)
        main.device.screenshot()
        began = clock.now
        assert DragList('LIST', area=VIEW).drag(main)
        assert clock.now - began < 1


class TestStill:
    @pytest.mark.parametrize('seed', range(12))
    def test_creep(self, clock, seed):
        np.random.seed(seed)
        # 1.5 to 2.4 s to the last px, 860 waits of 12-22 ended in their timeout: still enough once it is slow
        device = CreepingList(clock, view=VIEW)
        device.creep = (0, 17, 5, 1, 1, 1, 0)
        main = module(device)
        main.device.screenshot()
        rows = DragList('LIST', area=VIEW)
        rows.offset = 0
        assert rows.drag(main)
        # The look that shows 5 px more ends the wait
        assert device.left == (1, 1, 1, 0)
        # What it creeps on after that is in the measure of the next drag, at every length a drag can have
        for forward in (True, True, False, False) * 10:
            assert rows.drag(main, forward=forward)
            assert abs(rows.offset - device.offset) <= 3

    def test_pictures_play(self, clock):
        # Up to a fifth of the list plays: it stands still all the same, and no wait runs into its timeout
        device = LivelyList(clock, view=VIEW)
        device.playing = [(632, 152, 728, 248), (856, 344, 952, 440)]
        main = module(device)
        main.device.screenshot()
        rows = DragList('LIST', area=VIEW)
        began = clock.now
        assert rows.drag(main)
        assert clock.now - began < 1
        began = clock.now
        device.offset = 0
        main.device.screenshot()
        assert not rows.drag(main, forward=False)
        # The spring back is waited for, it is no move, neither after the slow drag
        assert clock.now - began < 3

    def test_never_still(self, clock):
        device = LivelyList(clock, view=VIEW)
        device.playing = [VIEW]
        main = module(device)
        main.device.screenshot()
        DragList('LIST', area=VIEW).drag(main)
        assert clock.now < 1010


    def test_plain(self, clock):
        # An empty list seen through the noise of the video: its end, not a list that goes on for ever
        device = SimDevice(clock)
        rng = np.random.default_rng(5)
        device.render = lambda: np.clip(rng.normal(120, 2, (720, 1280, 3)), 0, 255).astype(np.uint8)
        device.screenshot()
        assert DragList('LIST', area=VIEW).insight(module(device), find=lambda: None) is None
        assert len(device.drags) == 2


class TestWholeRows:
    """
    Cards of one height look alike: a list that moved by whole rows is no list at its end
    """
    @pytest.mark.parametrize('area, files, top, pitch', [
        ((195, 120, 1215, 690), ('shop/shiny_top', 'shop/shiny_top_bought'), 60, 240),
        ((548, 76, 1226, 656), ('event/shop_top', 'event/jp_event_shop'), 60, 241),
        ((105, 138, 895, 660), ('planner/bag_sub_1', 'planner/bag_sub_2', 'planner/bag_sub_3'), 0, 111),
    ], ids=['shiny', 'event_shop', 'bag'])
    @pytest.mark.parametrize('known', [True, False])
    def test_moved(self, clock, area, files, top, pitch, known):
        rows = []
        for file in files:
            view = list_frame(file, area)
            rows += [view[y:y + pitch] for y in range(top, len(view) - pitch + 1, pitch)]
        device = SimList(clock, view=area, slop=0)
        device.content = np.concatenate(rows * 2)
        device.length = len(device.content)
        main = module(device)
        dl = DragList('LIST', area)
        for shift in (pitch - 4, pitch, pitch + 5, 2 * pitch):
            for start in (0, 37):
                device.offset = start
                main.device.screenshot()
                dl.offset = 0 if known else None
                finger = area[1] + 20 + shift
                assert dl._drag(main, (600, finger), (600, area[1] + 20)) == (shift if known else 0), (shift, start)
        # At its top it does not move
        device.offset = 0
        main.device.screenshot()
        assert dl._drag(main, (600, area[1] + 20), (600, area[1] + 20 + pitch)) is None


# Cards of one width beside each other: frame, x of the first one, how many whole ones
TASK_CARDS = [('battle_pass/task_weekly_progress', 382, 1), ('battle_pass/task_weekly_mid', 472, 1),
              ('battle_pass/task_weekly_claimed', 369, 1)]
HERO_CARDS = [('training/hero_tab', 700, 6)]
HERO_CARDS_JP = [('training/jp_tab_hero', 700, 6)]


class TestWholeCards:
    @pytest.mark.parametrize('area, frames, pitch', [
        ((320, 440, 740, 560), TASK_CARDS, 179), ((700, 70, 1270, 540), HERO_CARDS, 92),
        ((700, 70, 1270, 540), HERO_CARDS_JP, 92)], ids=['task_row', 'heroes', 'jp_heroes'])
    @pytest.mark.parametrize('cards', [1, 2, 3])
    def test_moved(self, clock, area, frames, pitch, cards):
        """A row that went on by whole cards was taken for unmoved (游记, live 12-04): a second drag would skip some"""
        x1, y1, x2, y2 = area
        strips = []
        for file, left, count in frames:
            strips.append(image_load(f'collection/{file}.webp')[y1:y2, left:left + count * pitch])
        device = SimList(clock, view=area, slop=0, vertical=False)
        device.content = np.concatenate(strips * 4, axis=1).transpose(1, 0, 2)
        device.length = len(device.content)
        main = module(device)
        dl = DragList('LIST', area, direction='right')
        for shift in (cards * pitch - 4, cards * pitch, cards * pitch + 5):
            if shift > (x2 - x1) * 0.88:
                continue
            for start in (0, 37):
                device.offset = start
                main.device.screenshot()
                dl.offset = 0
                assert dl._drag(main, (x1 + 20 + shift, 500), (x1 + 20, 500)) == shift, (shift, start)
        # At its start it does not move
        device.offset = 0
        main.device.screenshot()
        moved = dl._drag(main, (x1 + 20, 500), (x1 + 20 + pitch, 500))
        assert moved is None


class TestMove:
    @pytest.mark.parametrize('distance', [60, 200, 430, 700, -300])
    def test_distance(self, clock, distance):
        device = SimList(clock, view=VIEW, slop=0)
        device.offset = 400
        main = module(device)
        main.device.screenshot()
        rows = DragList('LIST', area=VIEW)
        rows.offset = 400
        assert rows.move(main, distance)
        assert abs(rows.offset - 400 - distance) <= 40
        # What was measured is where the list is
        assert rows.offset == device.offset

    def test_up(self, clock):
        # On is up: the start of the list is its bottom
        device = SimList(clock, view=VIEW, slop=0)
        device.offset = device.max_offset
        main = module(device)
        main.device.screenshot()
        rows = DragList('LIST', area=VIEW, direction='up')
        rows.offset = 0
        assert rows.move(main, 300)
        assert rows.offset == device.max_offset - device.offset
        assert abs(rows.offset - 300) <= 40

    def test_end(self, clock):
        device = LivelyList(clock, view=VIEW)
        main = module(device)
        main.device.screenshot()
        rows = DragList('LIST', area=VIEW)
        rows.offset = 0
        assert rows.move(main, 5000)
        assert rows.offset == device.offset == device.max_offset
        # A drag that goes about anywhere is measured too
        assert rows.drag(main, forward=False)
        assert rows.offset == device.offset < device.max_offset
        # A place not known is not measured, until the start is
        rows.offset = None
        assert rows.drag(main, forward=False)
        assert rows.offset is None
        rows.drag_to_start(main)
        assert rows.offset == 0 == device.offset


def list_frame(file, area):
    x1, y1, x2, y2 = area
    return image_load(f'collection/{file}.webp')[y1:y2, x1:x2]


# A frame of the lists the script drags, CN and JP: name, area, vertical, frame
FRAMES = [
    ('BUILDING_LIST', (60, 85, 1040, 660), True, 'home/building_bubble_mid'),
    ('ORDER_VIEW', (420, 100, 1250, 612), True, 'home/order_top'),
    ('SHOP_LIST', (60, 170, 530, 610), True, 'home/seed_shop'),
    ('PANEL_RECIPES', (345, 175, 825, 640), True, 'home/produce_bench_goods'),
    ('SHINY_GRID', (195, 120, 1215, 690), True, 'shop/shiny_top'),
    ('MALL_GRID', (430, 140, 1232, 625), False, 'shop/mall_crisis'),
    ('HERO_CARD_LIST', (700, 70, 1270, 540), False, 'training/hero_tab'),
    ('HERO_CARD_LIST', (700, 70, 1270, 540), False, 'training/jp_tab_hero'),
    ('ABYSS_CARD_LIST', (100, 150, 1180, 600), False, 'abyss/stages'),
    ('ABYSS_CARD_LIST', (100, 150, 1180, 600), False, 'abyss/jp_stages_mode2'),
    ('DUNGEON_CARD_LIST', (40, 160, 710, 560), False, 'dungeon/catalog'),
    ('MAIN_QUEST_CARD_LIST', (650, 150, 1240, 540), False, 'dungeon/main_quest_ch3'),
    ('MAIN_QUEST_CARD_LIST', (650, 150, 1240, 540), False, 'dungeon/jp_main_quest_ch3_end'),
    ('EVENT_SHOP_GRID', (548, 76, 1226, 656), True, 'event/shop_top'),
    ('EVENT_SHOP_GRID', (548, 76, 1226, 656), True, 'event/jp_event_shop'),
    ('EVENT_STAGE_LIST', (60, 130, 780, 600), False, 'event/stages_top'),
    ('EVENT_STAGE_LIST', (60, 130, 780, 600), False, 'event/jp_event_stages_top'),
    ('EVENT_TABS', (20, 100, 300, 600), True, 'event/stages_top'),
    ('EVENT_TABS', (20, 100, 300, 600), True, 'event/jp_event_stages_top'),
    ('EVENT_CONTENT', (330, 200, 1250, 640), True, 'freebies/event_task_claimable'),
    ('SHOP_TAB_BAR', (150, 660, 1130, 699), False, 'freebies/shop_daily_free'),
    ('BAG_LIST', (105, 138, 895, 660), True, 'planner/bag_sub_1'),
    ('BOX_OPTIONS', (470, 222, 1140, 512), True, 'bag/s04_pick_wuyue'),
    ('BOX_OPTIONS', (470, 222, 1140, 512), True, 'bag/jp_box_open'),
    ('BATTLE_PASS_TASK_LIST', (320, 440, 740, 560), False, 'battle_pass/task_weekly_mid'),
    ('BATTLE_PASS_TASK_LIST', (320, 440, 740, 560), False, 'battle_pass/jp_task_daily'),
    ('OTHER_SETTINGS_LIST', (80, 145, 340, 535), True, 'settings/settings_other_top'),
    ('OTHER_SETTINGS_LIST', (80, 145, 340, 535), True, 'settings/jp_other_top_on'),
    ('SIDE_QUEST_LIST', (40, 85, 405, 565), True, 'trial/page_select_1'),
    ('SIDE_QUEST_LIST', (40, 85, 405, 565), True, 'trial/jp_page_select_1'),
    ('TECH_TREE', (0, 100, 1280, 560), False, 'home/tech_tree'),
]


class TestFrames:
    @pytest.mark.parametrize('name, area, vertical, file', FRAMES, ids=[f'{f[0]}-{f[3]}' for f in FRAMES])
    def test_still_or_moved(self, name, area, vertical, file):
        rows = DragList(name, area, direction='down' if vertical else 'right')
        view = list_frame(file, area)
        axis = 0 if vertical else 1
        assert rows.is_same_view(view, view)
        # Brighter by a little, like the glow of a page: the same place. So are the last px of a scroll
        assert rows.is_same_view(view, np.clip(view.astype(int) + 6, 0, 255).astype(np.uint8))
        assert rows.is_same_view(view, np.roll(view, -4, axis=axis))
        for shift in (16, 40):
            assert not rows.is_same_view(view, np.roll(view, -shift, axis=axis)), shift

    @pytest.mark.parametrize('area, before, after', [
        # The tiles at work, bubbles that come and go, minutes apart
        ((60, 85, 1040, 660), 'home/building', 'home/building_collected'),
        ((60, 85, 1040, 660), 'home/building', 'home/building_top_bubble'),
        ((60, 85, 1040, 660), 'home/building_bubble_mid', 'home/hatch_building_end'),
        # The card selected is another one
        ((345, 175, 825, 640), 'home/produce_brick_done', 'home/produce_brick_working'),
        # Nearly plain, with a picture that plays behind it
        ((20, 100, 300, 600), 'event/jp_event_guide1', 'event/jp_event_guide2'),
        ((20, 100, 300, 600), 'event/jp_event_guide2', 'event/jp_event_guide3'),
    ])
    def test_same_place(self, area, before, after):
        assert DragList('LIST', area).is_same_view(list_frame(before, area), list_frame(after, area))

    def test_other_place(self):
        area = (60, 170, 530, 610)
        rows = DragList('SHOP_LIST', area)
        before, after = (list_frame(f, area) for f in ('home/seed_shop', 'home/seed_shop_scrolled'))
        assert not rows.is_same_view(before, after)
        # Every card is 186 px high: the views tell one row from two
        assert abs(view_shift(before, after, range(1, 350)) - 222) <= 2
        assert abs(view_shift(after, before, range(-1, -350, -1)) + 222) <= 2
        # Nothing shared
        other = list_frame('home/building', area)
        assert view_shift(before, other, range(1, 350)) is None
