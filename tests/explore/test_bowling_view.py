"""The direction of the rear view from the barrels on screen, on drawn views: the tops of the templates on noise."""
import cv2
import numpy as np
import pytest

from tasks.explore.minigames import bowling_view as view
from tasks.explore.minigames.bowling import _barrels
from tasks.explore.minigames.bowling_plan import spec_plan
from tasks.explore.minigames.data import minigame_spec


def _board(pid):
    spec = minigame_spec(pid)
    origin = spec.object_world_pos(spec.objects_by_tag('start')[0])
    return spec, origin, [spec.object_world_pos(o) for o in _barrels(spec)]


def _draw(pid, yaw, *, night=0, gone=0, contrast=1.):
    """A view along yaw, the first `gone` barrels knocked over."""
    _, origin, barrels = _board(pid)
    rng = np.random.default_rng(3)
    gray = cv2.GaussianBlur(rng.normal(110, 60, (720, 1280)).astype(np.float32), (0, 0), 3) * 1.
    top = view._tops()[night]
    for x, y, depth in sorted(view.project(origin, barrels[gone:], yaw), key=lambda p: -p[2]):
        width = view.BARREL * view.FOCAL / depth
        face = cv2.resize(top, None, fx=width / view.TEMPLATE_WIDTH, fy=width / view.TEMPLATE_WIDTH)
        left, upper = round(x - face.shape[1] / 2), round(y - view.ABOVE * width)
        if left < 0 or upper < 0 or left + face.shape[1] > 1280 or upper + face.shape[0] > 720:
            continue
        gray[upper:upper + face.shape[0], left:left + face.shape[1]] = 110 + (face - 110.) * contrast
    return cv2.cvtColor(np.clip(gray, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2RGB)


@pytest.mark.parametrize('night', (0, 1))
def test_the_barrels_tell_the_direction_where_the_minimap_is_off(night):
    # 20202 12-24 14:24:55: the minimap read 339.2°, the view was 336.5°
    spec = minigame_spec(20202)
    assert view.barrel_yaw(_draw(20202, 336.5, night=night), spec, 339.2) == pytest.approx(336.5, abs=.5)


@pytest.mark.parametrize('pid', (12035, 12036, 20009, 20095, 20202, 20203))
def test_every_board_is_read_along_its_first_lane(pid):
    spec = minigame_spec(pid)
    lane = spec_plan(spec)[0][0]
    seen = view.barrel_yaw(_draw(pid, lane - 4.), spec, lane)
    # Fewer than VISIBLE barrels in the view: the kept yaw counts
    assert seen is None or seen == pytest.approx((lane - 4.) % 360, abs=.7)


def test_two_barrels_knocked_over_do_not_matter():
    spec = minigame_spec(20202)
    assert view.barrel_yaw(_draw(20202, 336.5, gone=2), spec, 339.5) == pytest.approx(336.5, abs=.5)


def test_a_view_without_the_barrels_tells_nothing():
    spec = minigame_spec(20202)
    # Another direction than expected, an empty meadow, a wrong picture
    assert view.barrel_yaw(_draw(20202, 336.5), spec, 270.) is None
    assert view.barrel_yaw(_draw(20202, 336.5, gone=10), spec, 336.5) is None
    assert view.barrel_yaw(None, spec, 336.5) is None
    assert view.barrel_yaw(np.zeros((360, 640, 3), np.uint8), spec, 336.5) is None
