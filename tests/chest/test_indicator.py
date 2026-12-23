import math

import pytest
from alasio.testing.screenshot import image

from module.base.base import ModuleBase
from tasks.chest.indicator import chest_indicators
from tasks.map.resource.resource import angle_diff


class TestIndicator:
    @image('chest/indicator.webp')
    def test_indicator(self, main: ModuleBase):
        # The gold chest 400359 on the cliff of 缘岩山地, 20 m away, off screen to the left
        found = chest_indicators(main)
        assert len(found) == 1
        indicator = found[0]
        assert abs(indicator.point[0] - 222) < 5 and abs(indicator.point[1] - 375) < 5
        assert indicator.distance == 20
        assert indicator.side == 'left'

    @image('chest/above.webp')
    def test_above_diagonal_arrow(self, main: ModuleBase):
        # Diagonal green arrow on the top arc of the circular HUD orbit ring ((732, 136), offset (+11, -29))
        found = chest_indicators(main)
        assert len(found) == 1
        assert found[0].distance == 4
        assert found[0].side == 'up'

    @image('base/world_day.webp')
    def test_none(self, main: ModuleBase):
        assert chest_indicators(main) == []

    @image('map/bigmap/arrival.webp')
    def test_not_on_map(self, main: ModuleBase):
        assert chest_indicators(main) == []


class TestIndicatorPosition:
    def test_bearing(self):
        from tasks.chest.indicator import ChestIndicator, indicator_position
        # Straight ahead, the camera to the north: 10 m north of the player
        ahead = indicator_position(ChestIndicator((640, 300), 10), (5., 5.), 0.)
        assert abs(ahead[0] - 5.) < 1e-6 and abs(ahead[1] - 15.) < 1e-6
        # 240 px right of the middle, the camera 5 m behind her and to the east: 21 degrees for the camera, 31 for her
        right = indicator_position(ChestIndicator((880, 300), 10), (0., 0.), 90.)
        assert math.dist(right, (0., 0.)) == pytest.approx(10.)
        assert math.degrees(math.atan2(*right)) == pytest.approx(90. + 31.4, abs=0.2)
        # Up or down arrows still give the bearing, side arrows and unreadable distances do not
        assert indicator_position(ChestIndicator((640, 30), 10, 'up'), (0., 0.), 0.) is not None
        assert indicator_position(ChestIndicator((20, 300), 10, 'left'), (0., 0.), 0.) is None
        assert indicator_position(ChestIndicator((640, 300), 0), (0., 0.), 0.) is None

    @pytest.mark.parametrize('point, distance, real', [
        ((752, 307), 32, 14), ((790, 296), 27, 14), ((814, 297), 27, 20), ((828, 288), 23, 21), ((858, 187), 23, 24),
        ((866, 213), 39, 22)])
    def test_in_view(self, point, distance, real):
        # Chest (-429.5, -359.6) of the data, her place and view by the minimap (12-04): 6 to 11 degrees off before
        from tasks.chest.indicator import ChestIndicator
        assert ChestIndicator(point, distance).bearing == pytest.approx(real, abs=3)

    @pytest.mark.parametrize('point, distance, side, real', [
        ((904, 184), 19, 'right', 32), ((924, 194), 18, 'right', 37), ((944, 206), 16, 'right', 44),
        ((1046, 319), 21, 'right', 88), ((438, 569), 27, '', -133), ((698, 595), 2, '', 172)])
    def test_held(self, point, distance, side, real):
        # Out of view, also where the arrow was not seen: the place on the ellipse, not the one on the screen
        from tasks.chest.indicator import ChestIndicator
        assert abs(angle_diff(ChestIndicator(point, distance, side).bearing, real)) < 20
