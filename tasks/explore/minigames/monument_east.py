"""Approach the second slide of PL20386 from the east after verifying the first release."""
import math
import re
import time

from alasio.base.timer import Timer
from alasio.logger import logger

from module.base.lang import game_lang
from tasks.explore.minigames.cage_route import _floor
from tasks.explore.minigames.data import minigame_spec, solve_t13_monument_square
from tasks.explore.minigames.monument import OCR_MONUMENT_PROGRESS, PUSH, _switch_leg, push_aligned
from tasks.explore.minigames.monument_corner import _observation, _steady
from tasks.explore.minigames.monument_east_pin import east_pin, tree_read
from tasks.map.control.joystick import walk_pulse
from tasks.map.control.waypoint import GotoController, MotionModel
from tasks.map.resource.resource import angle_diff, bearing

STARTS = ((755.68, -149.71), (756.27, -149.74))
CORNERS = ((757.1, -149.45), (757., -146.9), (755.6, -144.32))
STANCE = (755.66, -144.82)
_REREAD = object()


def _read(board, step, origin):
    """Keep both the original and expected positions blocked until the new prompt is isolated."""
    from tasks.explore.minigames.runner import OCR_MG_INTERACT, parse_progress_pair

    ui = board.ui
    image = ui.device.image
    observed = _observation(board, step['box_pos'])
    if not observed or ui.is_field_locked_on(image):
        return None
    here = observed[0]
    walk = ui.nav_walk(board.spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.tags is None or mesh.vertex_y is None:
        return None
    y = _floor(mesh, here)
    if (y is None or not abs(y - step['box_pos'][2]) < .75
            or any(math.dist(here, p[:2]) < 1.4 for p in (*board.tablets, origin))
            or parse_progress_pair(OCR_MONUMENT_PROGRESS.ocr_single_line(image)) != (0, 2)):
        return None
    rows = OCR_MG_INTERACT.detect_and_ocr(image)
    # A distant waypoint above the strip read 1207m on both departure
    # frames. It can never count as a push or suppress another action.
    actions = [row for row in rows if 300 <= row.center[1] <= 427]
    if len(rows) - len(actions) > 1:
        return None
    for row in rows:
        if 300 <= row.center[1] <= 427:
            continue
        if (re.fullmatch(r'[1-9]\d{3}m', row.ocr_text.strip())
                and 824 <= row.center[0] <= 905 and 253 <= row.center[1] <= 278):
            continue
        if not east_pin(image, board.spec, here, observed[1], row):
            if len(rows) == 1 and image is ui.device.image and tree_read(image, here, observed[1], row):
                return observed, _REREAD
            return None
    if (len(actions) > 1 or (actions and (actions[0].ocr_text.strip() not in PUSH
            or not actions[0].score >= .9 or math.dist(actions[0].center, (808, 364)) > 8.))):
        return None
    if image is not ui.device.image:
        return None
    return observed, actions[0] if actions else None


def _at_stance(board, step, origin, here):
    box = step['box_pos']
    if (not push_aligned(here, step) or math.dist(here, origin[:2]) <= 2.8
            or any(math.dist(here, p[:2]) <= 2.8 for p in board.tablets if p != box)):
        return False
    offset = math.dist(here, STANCE)
    if offset <= .55:
        return True
    # 23:43:04: the unique push row was already visible at (756.35, -144.84).
    # The next pulse took us from 2.33 to 1.01 m, inside the collision margin.
    # Only stop short on the outer approach and close to the intended push axis.
    return (offset <= .8 and 2.2 <= math.dist(here, box[:2]) <= 2.42
            and abs(angle_diff(bearing(here, box), bearing(box, step['to_pos']))) <= 14.)


def push_second(board, first, step):
    """Only called after the current run's first push and two empty readings at its origin."""
    spec, ui = board.spec, board.ui
    if (game_lang() != 'cn' or spec.id != 20386 or spec != minigame_spec(20386)
            or [first, step] != solve_t13_monument_square(spec)[:2]):
        return None
    box, origin = step['box_pos'], first['box_pos']
    if (board.solved or board.raised or first['to_pos'] != box or len(board.tablets) != 2
            or box not in board.tablets or not any(p[:2] == (751.527, -155.708) for p in board.tablets)):
        return False
    last = ui.minimap.position
    if last is None or not ui._has_nav_context():
        return False
    if min(math.dist(last, point) for point in STARTS) > .42:
        return None
    remaining = CORNERS
    previous = row = pending = None
    discarded = None
    last_view = 0.
    steps = turns = 0
    aim = bearing(box, step['to_pos'])
    for _ in ui.loop(skip_first=False, timeout=Timer(48., count=4)):
        stamp = time.monotonic()
        reading = _read(board, step, origin)
        if reading is None:
            return False
        current, action = reading
        here, camera, _ = current
        if math.dist(here, last) > (.4 if not steps else 1.9):
            return False
        if not steps and (action is not None or not push_aligned(here, first)
                          or abs(angle_diff(camera, bearing(origin, box))) > 22.):
            return False
        if time.monotonic() - stamp > 1.25:
            previous = row = None
            continue
        if action is _REREAD:
            if steps != 1 or turns or discarded is not None:
                return False
            discarded = stamp, current
            previous = row = None
            continue
        if discarded is not None and steps == 1:
            # Reacquire two empty views after the bad reading. Each must
            # also be fresh relative to the discarded scene.
            when, rejected = discarded
            if (action is not None or stamp - when > 4. or math.dist(rejected[0], here) > .25
                    or abs(angle_diff(rejected[1], camera)) > 6.):
                return False
            if not _steady(rejected, current):
                previous = row = None
                continue
        prior = previous
        stable = _steady(prior, current) and 0. < stamp - last_view <= 2.5
        last_view = stamp
        previous, prior_row, row = current, row, action
        if not stable:
            continue
        ui.nav_height_track(here)
        if len(remaining) == 1 and _at_stance(board, step, origin, here):
            error = angle_diff(aim, camera)
            paired = (prior_row is not None and action is not None and math.dist(prior_row.center, action.center) <= 6.
                      and _at_stance(board, step, origin, prior[0]))
            if math.dist(here, STANCE) > .55:
                # The wider stance needs two prompts before turning as well as
                # after it. Retain the original terrain check without walking.
                if not paired:
                    continue
                image = ui.device.image
                if (ui.nav_gate_at(spec.plane, remaining[0])
                        or not _switch_leg(ui, spec, here, remaining[0], box[2], [*board.tablets, origin])
                        or image is not ui.device.image or time.monotonic() - stamp > 1.25):
                    return False
            if abs(error) > 22.:
                if turns >= 3:
                    return False
                ui.joystick.camera_turn(max(-126., min(126., error * .84)))
                ui._mg_settle(.8)
                turns += 1
                previous = row = None
                last = here
                continue
            if not paired or abs(angle_diff(aim, prior[1])) > 22.:
                continue
            logger.info(f'T13 pl=20386: confirmed second push at {here}, camera={camera:.1f}')
            ui.device.click(action.button)
            return True
        if turns:
            return False
        gap = math.dist(here, remaining[0])
        if pending is not None and gap > pending - .12:
            return False
        if gap <= .81:
            remaining = remaining[1:]
            if not remaining:
                return False
        end = remaining[0]
        if (steps >= 9 or ui.nav_gate_at(spec.plane, end)
                or not _switch_leg(ui, spec, here, end, box[2], [*board.tablets, origin])):
            return False
        # 10:36:25: a continuous walk passed the stance three times
        # and coasted off its north side. Release before the next frame.
        last, pending = here, math.dist(here, end)
        duration = min(900, max(180, round(1000 * (pending - .25) / MotionModel.WALK_SPEED)))
        logger.info(f'T13 pl=20386: approach the east side from {here} towards {end}')
        walk_pulse(ui.device, bearing(here, end) - camera - GotoController.CONE_OFFSET, duration)
        ui._mg_settle(.45)
        previous = row = None
        steps += 1
    return False
