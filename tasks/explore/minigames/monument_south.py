"""PL20385. Move the inspection camera off the tracked distance covering the ordinary drag origin."""
import math
import re
import time

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD
from assets.explore.monument.asset import MG_TABLET_FRONT
from module.base.button import get_button
from module.base.lang import game_lang
from module.device.control import TouchBuilder
from tasks.explore.minigames import monument, monument_corner
from tasks.explore.minigames.monument_realign import MOVED, SWITCH, _layout
from tasks.map.control.joystick import CONTACT_CAMERA
from tasks.map.resource.resource import angle_diff, bearing

# Where every camera drag began until 12-22, under the tracked distance here. They begin higher now (CAMERA_DRAG_START),
# this only tells the view the turn below was made for
DRAG_ORIGIN = (900, 300)


def _tracker(row, centre):
    return (re.fullmatch(r'[1-9][0-9]{2,3}m', row.ocr_text.strip()) and row.score >= .95
            and math.dist(row.center, centre) <= 7.)


def _overlap(rows):
    if len(rows) != 3:
        return None
    tracked, first, second = sorted(rows, key=lambda row: row.center[1])
    # 19:27:08. A slightly closer stop moved the same tracker 19 px
    # left and reversed the order of the two offers. Neither is tapped.
    if _tracker(tracked, (903, 294)):
        switch, push = first, second
    elif _tracker(tracked, (884, 294)):
        switch, push = second, first
    else:
        return None
    x1, y1, x2, y2 = tracked.box
    x, y = DRAG_ORIGIN
    if (not x1 <= x <= x2 or not y1 <= y <= y2 or switch.ocr_text.strip() not in monument.PRESS
            or push.ocr_text.strip() not in monument.PUSH or not min(switch.score, push.score) >= .95
            or math.dist(first.center, (808, 340)) > 6. or math.dist(second.center, (808, 389)) > 6.):
        return None
    return tracked.ocr_text.strip(), switch.center, push.center


def _safe(board, observed):
    ui = board.ui
    if (not observed or not _layout(board, SWITCH) or not ui._has_nav_context() or ui.joystick.is_down
            or ui.appear(GET_REWARD) or ui.is_field_locked_on()
            or not ui.is_hp_bar() or not .98 <= ui.hp_ratio() <= 1.):
        return False
    here = observed[0]
    return (math.dist(here, monument_corner.SOUTH_STANCE) <= .65
            and 1.4 <= math.dist(here, MOVED[:2]) <= 2.35
            and all(math.dist(here, p[:2]) > 2.8 for p in (*board.tablets, *board.raised) if p != MOVED)
            and monument_corner._clear(board, here, monument._WEST_CORNERS[0], MOVED))


def _zero(image):
    from tasks.explore.minigames.runner import parse_progress_pair

    return parse_progress_pair(monument.OCR_MONUMENT_PROGRESS.ocr_single_line(image)) == (0, 2)


def tablet_face(board, target, observed, rows):
    """17:47:36. Resolve a view of the actual stone, never a choice between two rows."""
    if (target != MOVED or not _safe(board, observed) or not 11. <= observed[1] <= 20.
            or math.dist(observed[0], (118.72, 1221.52)) > .2 or len(rows) != 2):
        return None
    push, press = sorted(rows, key=lambda row: row.center[1])
    if (push.ocr_text.strip() not in monument.PUSH or press.ocr_text.strip() not in monument.PRESS
            or min(push.score, press.score) < .96 or math.dist(push.center, (808, 340)) > 5.
            or math.dist(press.center, (808, 389)) > 5.):
        return None
    image = board.ui.device.image
    face = get_button(MG_TABLET_FRONT).match(image)
    if not face or math.dist(face.area.center(), (633, 244)) > 15. or not _zero(image):
        return None
    return face.area.center()


def _pan(ui):
    # 16:27:05. Repeating the normal drag at (900,300) left the
    # camera at 82 degrees. Keep the entire gesture above both rows
    # and left of the marker. 196 px matches the 10:39:12 turn.
    x, y = 832, 240
    gesture = TouchBuilder(ui.device, contact=CONTACT_CAMERA)
    gesture.down(x, y).commit().wait(30)
    for i in range(1, 11):
        gesture.move(x - round(196 * i / 10), y).commit().wait(15)
    gesture.wait(80).up().commit().send()


def _verify(board, origin):
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    ui = board.ui
    direction = bearing(MOVED, (119.548, 1226.024))
    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(7., count=3)):
        stamp = time.monotonic()
        observed = monument_corner._observation(board, MOVED)
        if not _safe(board, observed) or math.dist(origin[0], observed[0]) > .25:
            return False
        here, camera, _ = observed
        if (not -150. <= angle_diff(camera, origin[1]) <= -35.
                or (abs(angle_diff(camera, direction)) > 22. and abs(angle_diff(camera, 310.)) > 6.)):
            previous = None
            continue
        image = ui.device.image
        rows = sorted(OCR_MG_INTERACT.detect_and_ocr(image), key=lambda row: row.center[1])
        if len(rows) == 2 and _tracker(rows[1], (937, 523)):
            rows.pop()
        if len(rows) == 2:
            face = tablet_face(board, MOVED, observed, rows)
            if not face or image is not ui.device.image or time.monotonic() - stamp > 1.25:
                return False
            if (previous and 0. < stamp - previous[0] <= 2.5 and monument_corner._steady(previous[1], observed)
                    and math.dist(previous[2], face) <= 4.):
                logger.info(f'T13 pl=20385: verified tablet face at {face} after moving past the tracker')
                return True
            previous = stamp, observed, face
            continue
        if (len(rows) != 1 or rows[0].ocr_text.strip() not in monument.PUSH or not rows[0].score >= .95
                or math.dist(rows[0].center, (808, 364)) > 8. or not _zero(image)
                or image is not ui.device.image or time.monotonic() - stamp > 1.25):
            return False
        if (previous and 0. < stamp - previous[0] <= 2.5 and monument_corner._steady(previous[1], observed)
                and math.dist(rows[0].center, previous[2]) <= 6.):
            logger.info(f'T13 pl=20385: verified isolated tablet from the south at {here}')
            return True
        previous = stamp, observed, rows[0].center
    return False


def clear_marker_turn(board, target, observed):
    """Only after one ineffective turn. The two simultaneous actions cannot prove a slide."""
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    if (target != MOVED or game_lang() != 'cn' or not _layout(board, SWITCH)
            or math.dist(observed[0], (118.82, 1221.69)) > .2 or abs(angle_diff(observed[1], 83.)) > 6.):
        return None
    ui = board.ui
    image = ui.device.image
    first = _overlap(OCR_MG_INTERACT.detect_and_ocr(image))
    if not first:
        return None
    if not _safe(board, observed) or not _zero(image) or image is not ui.device.image:
        return False
    started = time.monotonic()
    for _ in ui.loop(skip_first=False, timeout=Timer(2., count=2)):
        stamp = time.monotonic()
        current = monument_corner._observation(board, target)
        if not _safe(board, current) or stamp - started > 2.:
            return False
        if not monument_corner._steady(observed, current):
            continue
        image = ui.device.image
        other = _overlap(OCR_MG_INTERACT.detect_and_ocr(image))
        if (not other or other[0] != first[0] or math.dist(other[1], first[1]) > 5.
                or math.dist(other[2], first[2]) > 5. or not _zero(image)
                or time.monotonic() - stamp > 1.25 or image is not ui.device.image):
            return False
        logger.info('T13 pl=20385: the tracked distance covers the camera gesture, inspect from above the rows')
        _pan(ui)
        ui._mg_settle(.8)
        return _verify(board, current)
    return False
