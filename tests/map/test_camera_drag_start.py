"""Where the camera drag begins: on the scene, not on a prompt."""
import cv2
import pytest

from tasks.explore.minigames.runner import OCR_MG_INTERACT
from tasks.map.control.joystick import CAMERA_DRAG_START


@pytest.fixture(scope='module')
def rows():
    # 20002, 12-22 18:41:44 (only the list of prompts is kept): four 金沙南瓜 to pick up. The drag from (900, 300)
    # pressed the first one, the next frame had three, the one after the next drag two, and the view had not turned
    image = cv2.cvtColor(cv2.imread('collection/explore/herd/pick_prompts_20002.webp'), cv2.COLOR_BGR2RGB)
    return [row.box for row in OCR_MG_INTERACT.detect_and_ocr(image)]


def on_a_row(point, rows):
    """The plate of a row goes from x=735 to the skill button at 950, a few px above and under its text."""
    return 735 <= point[0] <= 950 and any(top - 6 <= point[1] <= bottom + 6 for _, top, _, bottom in rows)


def test_the_camera_drag_begins_above_the_prompts(rows):
    assert len(rows) == 4
    assert on_a_row((900, 300), rows)
    assert not on_a_row(CAMERA_DRAG_START, rows)
    # Every further row moves the first one up by half of the 49 px between two; seven were seen (10101, 12-18), so
    # room for eight, four more than here
    first = min(top for _, top, _, _ in rows)
    assert not on_a_row(CAMERA_DRAG_START, [(735, first - 4 * 24.5, 950, first - 4 * 24.5 + 26)])
    assert CAMERA_DRAG_START[1] < first - 4 * 24.5 - 6
