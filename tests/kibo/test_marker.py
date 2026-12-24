"""
The marker of a special kibo: on frames of our own recordings of 12-20, where one flew above a boss for over an
hour, and the client's texture put on other real frames the way the game draws it.

Measured offline 12-22 on 326 recorded markers and 2500 frames of all tasks: see MARKER_SIMILARITY.
"""
import cv2
import numpy as np
import pytest

from tasks.kibo import marker as marker_module
from tasks.kibo.marker import (SpecialMarker, marker_bearing, marker_side, marker_template, marker_turn,
                               minimap_special, special_markers)

SCENES = ['base/world_day.webp', 'base/world_night.webp', 'chest/indicator.webp', 'chest/above.webp',
          'kibo/plate_world_day.webp', 'kibo/plate_world_night.webp', 'kibo/plate_world_pink.webp',
          'kibo/plate_world_bright.webp']


def load_screenshot(path):
    return cv2.cvtColor(cv2.imread(f'collection/{path}'), cv2.COLOR_BGR2RGB)


def draw(image, point, scale=.505, text='38m', opacity=1.):
    """The figure centred at `point`, the distance below it"""
    image = image.copy()
    colour, _ = marker_template(scale)
    alpha = cv2.imread(marker_module.MARKER_ICON, cv2.IMREAD_UNCHANGED)[..., 3].astype(np.float32) / 255
    h, w = colour.shape[:2]
    alpha = cv2.resize(alpha, (w, h), interpolation=cv2.INTER_AREA)[..., None] * opacity
    x, y = point[0] - w // 2, point[1] - h // 2
    image[y:y + h, x:x + w] = (image[y:y + h, x:x + w] * (1 - alpha) + colour * alpha).astype(np.uint8)
    if text:
        size = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, .42, 1)[0]
        cv2.putText(image, text, (point[0] - size[0] // 2, point[1] + 30), cv2.FONT_HERSHEY_SIMPLEX, .42,
                    (255, 255, 255), 1, cv2.LINE_AA)
    return image


@pytest.fixture(autouse=True)
def no_ocr(monkeypatch):
    monkeypatch.setattr(marker_module.Digit, 'ocr_single_line', lambda self, image: 38)


class TestDrawn:
    """Drawn, not recorded: near ones and the left, right and lower edge, until the live runs meet a real one"""

    @pytest.mark.parametrize('scene', SCENES)
    def test_no_marker(self, scene):
        assert special_markers(load_screenshot(scene)) == []

    @pytest.mark.parametrize('scale', [.495, .505, .515])
    @pytest.mark.parametrize('scene', SCENES)
    def test_drawn_marker(self, scene, scale):
        for point in ((600, 200), (330, 420), (980, 300), (230, 380), (1050, 360), (640, 590)):
            found = special_markers(draw(load_screenshot(scene), point, scale=scale, opacity=.85))
            assert len(found) == 1, (scene, point, found)
            assert abs(found[0].point[0] - point[0]) <= 3 and abs(found[0].point[1] - point[1]) <= 3
            assert found[0].distance == 38

    def test_chest_indicator_beside_it(self):
        found = special_markers(draw(load_screenshot('chest/indicator.webp'), (262, 375)))
        assert len(found) == 1 and abs(found[0].point[0] - 262) <= 3


class TestRecorded:
    """Real ones: 36 m up, so always at the top of the ellipse"""

    @pytest.mark.parametrize('scene, point, distance', [
        ('kibo/marker_up_left.webp', (502, 141), 44),
        ('kibo/marker_up_centre.webp', (542, 134), 47),
        ('kibo/marker_up_bright.webp', (659, 128), 40),
    ])
    def test_marker(self, monkeypatch, scene, point, distance):
        monkeypatch.undo()
        found = special_markers(load_screenshot(scene))
        assert len(found) == 1, found
        assert abs(found[0].point[0] - point[0]) <= 3 and abs(found[0].point[1] - point[1]) <= 3
        assert (found[0].distance, found[0].side) == (distance, 'up')
        assert found[0].similarity > .85

    def test_hidden_in_fight(self):
        # The same kibo a moment later, in the fight with the boss
        assert special_markers(load_screenshot('kibo/marker_hidden_in_fight.webp')) == []

    def test_not_on_minimap(self):
        assert minimap_special(load_screenshot('kibo/marker_up_left.webp')) is None


class TestSide:
    @pytest.mark.parametrize('point, side', [
        ((640, 360), ''), ((800, 200), ''), ((502, 141), 'up'), ((227, 360), 'left'), ((1053, 340), 'right'),
        ((640, 592), 'down'), ((457, 152), 'up'),
    ])
    def test_side(self, point, side):
        assert marker_side(point) == side

    def test_turn(self):
        # Always to the side it is on, and not at all once it is ahead and high up
        assert marker_turn(SpecialMarker((640, 128), 40, 'up')) == 0
        assert -50 < marker_turn(SpecialMarker((502, 141), 44, 'up')) < -20
        assert marker_turn(SpecialMarker((1053, 360), 30, 'right')) == 70
        assert marker_turn(SpecialMarker((227, 360), 30, 'left')) == -70
        assert marker_turn(SpecialMarker((640, 592), 30, 'down')) == 120


class TestBearing:
    def test_on_screen(self):
        assert marker_bearing(SpecialMarker((640, 300), 20), 90.) == pytest.approx(90.)
        # 21 degrees for the camera, 26 for her, 5 m before it
        assert marker_bearing(SpecialMarker((880, 300), 20), 350.) == pytest.approx(16.2, abs=.2)
        assert marker_bearing(SpecialMarker((880, 300), 0), 350.) == pytest.approx(11.1, abs=.2)

    def test_off_screen(self):
        assert marker_bearing(SpecialMarker((227, 360), 20, 'left'), 10.) == pytest.approx(300.)
        assert marker_bearing(SpecialMarker((1053, 360), 20, 'right'), 300.) == pytest.approx(10.)
