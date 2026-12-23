import os

import numpy as np
import pytest
from alasio.base.image.imfile import image_load

from module.base.base import ModuleBase, match_image
from module.config.config import Config
from module.ui.draggable_list import DragList, is_still
from tests.sim import SimDevice, SimList

COLLECTION = os.path.join(os.path.dirname(__file__), '..', '..', 'collection')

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
        # Stops after 2 consecutive non-moving drags and never re-runs find() on an unmoved view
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


def under_changing_light(image, phase):
    """The 3D scene behind a translucent panel: broad light that moves over the whole list"""
    height, width = image.shape[:2]
    y, x = np.mgrid[0:height, 0:width]
    light = 35 * np.sin(x / 70 + phase) + 35 * np.cos(y / 60 + phase * 1.3)
    return np.clip(image + light[..., None], 0, 255).astype(np.uint8)


class TestStill:
    @pytest.fixture(params=['home/building.webp', 'shop/shiny_cards.webp'])
    def view(self, request):
        """(screenshot, area of the list on it)"""
        from tasks.home.building import BUILDING_LIST_DRAG
        area = BUILDING_LIST_DRAG.area if request.param.startswith('home') else (195, 120, 1215, 690)
        return image_load(os.path.join(COLLECTION, request.param)), area

    def test_light_is_no_movement(self, view):
        image, (x1, y1, x2, y2) = view
        rows = image[y1:y2, x1:x2]
        assert not match_image(under_changing_light(rows, 2), under_changing_light(rows, 0))
        assert is_still(under_changing_light(rows, 2), under_changing_light(rows, 0))

    @pytest.mark.parametrize('pixels', [2, 4, 8, 20, 60, 200])
    def test_movement(self, view, pixels):
        image, (x1, y1, x2, y2) = view
        # Fewer rows, so that the moved view is still inside of the list
        y2 -= 200
        assert not is_still(image[y1 + pixels:y2 + pixels, x1:x2], image[y1:y2, x1:x2])

    def test_empty_list(self):
        blank = np.full((400, 400, 3), 40, dtype=np.uint8)
        assert is_still(blank, blank) == match_image(blank, blank)

    def test_wait_ends_under_changing_light(self, view, clock):
        """12-18 .. 12-22: 2161 of 3512 waits for the building list ran into the time limit"""
        image, area = view

        class Device(SimDevice):
            def render(self):
                return under_changing_light(image, self.clock.now * 3)

        rows = DragList('LIST', area=area)
        main = module(Device(clock))
        start = clock.now
        rows.wait_still(main)
        assert clock.now - start < 1

    @pytest.mark.parametrize('cost, glide', [(0.2, 2.), (0.6, 3.), (0.75, 3.2), (1.2, 3.2)])
    def test_wait_for_a_long_glide(self, monkeypatch, clock, cost, glide):
        """闪亮奇珍 on a busy host, 12-23: the wait gave up before it had seen the list at rest twice"""
        image = image_load(os.path.join(COLLECTION, 'shop/shiny_cards.webp'))
        x1, y1, x2, y2 = 195, 120, 1215, 490
        start = clock.now

        class Device(SimDevice):
            screenshot_cost = cost

            def render(self):
                left = max(1 - (self.clock.now - start) / glide, 0) * 40
                out = image.copy()
                out[y1:y2, x1:x2] = image[y1 + 200 - round(left):y2 + 200 - round(left), x1:x2]
                return out

        warnings = []
        monkeypatch.setattr('module.ui.draggable_list.logger.warning', warnings.append)
        DragList('LIST', area=(x1, y1, x2, y2)).wait_still(module(Device(clock)))
        assert not warnings
        # At rest, then two more looks and the 0.3 s
        assert glide < clock.now - start <= glide + 3 * cost + 0.3 + 1e-6

    @pytest.mark.parametrize('file', ['jp_hatch_nokibo', 'jp_hatch_idle', 'jp_hatch_slotted'])
    @pytest.mark.parametrize('pixels', [99, 198, 297, 395])
    def test_drag_by_whole_rows_is_a_move(self, file, pixels, clock):
        """Rows look alike: a list read as unmoved is taken for its end, and the recipes below are never seen"""
        from tasks.home.panel import PANEL_RECIPES
        x1, y1, x2, y2 = PANEL_RECIPES.area
        image = image_load(os.path.join(COLLECTION, 'home', f'{file}.webp'))

        class Device(SimDevice):
            dragged = False

            def drag(self, *args, **kwargs):
                self.dragged = True

            def render(self):
                out = image.copy()
                if self.dragged:
                    # what comes up from below is unknown: the part that is, and grey under it
                    out[y1:y2 - pixels, x1:x2] = image[y1 + pixels:y2, x1:x2]
                    out[y2 - pixels:y2, x1:x2] = 128
                return out

        # Only what is known of the moved list
        rows = DragList('LIST', area=(x1, y1, x2, y2 - pixels))
        assert rows.drag(module(Device(clock)))
