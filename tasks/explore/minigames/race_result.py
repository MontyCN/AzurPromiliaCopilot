"""Keep a failed race on screen until the exit button or a stable return to the world."""
import re
import time

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from assets.explore.race_result.asset import MG_RACE_CLEARED, MG_RACE_FAILED, MG_RACE_RESULT_EXIT
from module.base.lang import game_lang
from tasks.explore.minigames.look_time import EXIT_AGAIN


# Seconds the world has to show without a sign of the race
CLEAR_TIME = 1.


def _remaining(text, limit):
    cleaned = text.replace(' ', '')
    if not re.fullmatch(r'0[0-3][:：][0-5]\d', cleaned):
        return None
    seconds = 60 * int(cleaned[:2]) + int(cleaned[3:])
    return seconds if 0 <= seconds <= limit else None


def wait_race_result(ui, spec, course):
    """The minimap is still visible during an unfinished course, even after dismounting."""
    from tasks.explore.minigames.race import OCR_RACE_CLOCK, _active, _score

    if game_lang() != 'cn' or spec.type != 2 or course is None or getattr(ui, '_mg_active_race', None) is not course:
        return None
    # The Fris courses without challengeTime can start at 01:30 even
    # where the first reward has a 70 second limit.
    limit = course.limit if 'challengeTime' in spec.parsed_params() else max(course.limit, 90)
    previous = None
    next_read = 0.
    clear_views = set()
    last_view = None
    sent = None
    clicked = clear_since = 0.
    for _ in ui.loop(skip_first=False, timeout=Timer(limit + 15., count=3)):
        now = time.monotonic()
        if getattr(ui.device.image, 'shape', None) != (720, 1280, 3):
            return False
        if ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD) or (sent is not None and now - sent > 8.):
            return False
        # PL10053, 09:08: a finish below three stars shows CHALLENGE CLEARED with the same exit button
        heading = ui.appear(MG_RACE_FAILED) or ui.appear(MG_RACE_CLEARED)
        exit_visible = ui.appear(MG_RACE_RESULT_EXIT)
        if heading or exit_visible:
            clear_views.clear()
            previous = None
            if (not (heading and exit_visible) or (sent is not None and now - clicked < EXIT_AGAIN) or ui.is_in_main()
                    or _active(ui)):
                last_view = None
                continue
            view = ui.device.image[160:540:4, 320:960:4].tobytes()
            if last_view is not None and last_view != view:
                logger.info(f'T02 pl={spec.id}: verified race failure, leaving the result')
                ui.device.click(MG_RACE_RESULT_EXIT)
                clicked = now
                sent = now if sent is None else sent
            last_view = view
            continue
        last_view = None
        on_map = ui.is_in_main()
        active = _active(ui)
        if not active and not on_map:
            clear_views.clear()
            previous = None
            continue
        # A missed goal template must not let navigation steal the controls.
        if not active or now >= next_read:
            left = _remaining(OCR_RACE_CLOCK.ocr_single_line(ui.device.image), limit)
            if left is not None:
                if previous and left < previous[1] and abs(sum(previous) - (now + left)) <= 2.:
                    ui.device.stuck_record_clear()
                previous = now, left
            else:
                previous = None
            next_read = now + 3.
            if left is not None or (not active and _score(ui, len(course.seeds)) is not None):
                clear_views.clear()
                continue
        if active:
            clear_views.clear()
            continue
        if not clear_views:
            clear_since = now
        clear_views.add(ui.device.image[160:540:4, 320:960:4].tobytes())
        if len(clear_views) >= 3 and now - clear_since >= CLEAR_TIME:
            return True
    return False
