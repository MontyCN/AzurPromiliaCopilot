"""T24 阻止捣乱的地息灵: stand among the holes, strike a mole that shows its question mark twice in a row.

The reading is in mole_sight (question mark, the mound under it, the one hole that explains both), the stance and the
run to a mole in mole_stance. A decoy sapling has no question mark and costs 2 points: it is never a target.
"""
import math
from functools import lru_cache
import re
import time

import cv2
import numpy as np
from alasio.base.exception import GameStuckError
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from assets.explore.asset import (
    MG_CHALLENGE_CHECK,
    MG_CLOUD_RESULT_EXIT,
    MG_EXIT,
    MG_LINK_RESULT_HEADER,
    MG_SUBMAP_CHALLENGE_CHECK,
)
from assets.explore.mole.asset import (
    MG_MOLE_COMPLETE,
    MG_MOLE_GOAL,
    MG_MOLE_RESULT_EXIT,
    MG_MOLE_TIMER,
    MG_MOLE_UNLOCKED,
)
from module.base.button import ClickButton, get_button
from module.base.imread import imread
from module.base.lang import game_lang
from module.config.config_file import ConfigFile
from module.ocr.ocr import DigitCounter, Ocr
from tasks.combat.enemy import enemy_bars
from tasks.combat.field import FIGHT_LOCKON, KIBO_GUARD_HUD
from tasks.explore.minigames.cage_route import _floor
from tasks.explore.minigames.camps import _close_plate
from tasks.explore.minigames.cloud_readings import StableDigits
from tasks.kibo.plate import kibo_plates
from tasks.explore.minigames.look_time import EXIT_AGAIN
from tasks.explore.minigames.mole_sight import question_left, screen_angle, visible_moles
from tasks.explore.minigames.mole_stance import (
    REACH, STOP_MAX, STOP_SHORT, run_and_strike, run_pulse, stance_for, stance_key, strike_tap)
from tasks.map.control.state import MOUNT_AREA
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.world.world import FAILED, SKIP


class MoleCounter(DigitCounter):
    def format_result(self, result):
        # MG_MOLE_TIMER already matched the slash. PL12055 and PL12056
        # read the two panel edges as "11" in 001110 and 001115.
        if game_lang() == 'cn':
            # PL20016: the translucent slash in 00/08 read as 1 in
            # the evening and 11 in daylight. Keep both digits on each side.
            # PL12056 22:13 at night: 02/15 read as 02115 on 35 frames in a row.
            match = re.fullmatch(r'([0-9]{2})(?:11(08|10|15)|1(08|10|15))', result.replace(' ', ''))
            if match:
                current, total = int(match[1]), int(match[2] or match[3])
                if current <= total:
                    return current, total - current, total
        return super().format_result(result)


# The left objective is translucent. PL12055 had a villager behind it, making
# 0/10 read as 0110 or 0/-10. The opaque centre counter showed 00/10 throughout.
OCR_MOLE_GOAL = MoleCounter((566, 111, 710, 152), name='OCR_MOLE_GOAL')
OCR_MOLE_CLOCK = Ocr((564, 36, 717, 75), name='OCR_MOLE_CLOCK')
_Y, _X = np.ogrid[-30:30, -30:30]
_R2 = _X * _X + _Y * _Y
_RIM = (26**2 <= _R2) & (_R2 <= 28**2)
_FILL = (20**2 <= _R2) & (_R2 <= 23**2)


class _MoleScore(StableDigits):
    """Compare both opaque panels. Only reuse a twice-read, unchanged score between strikes."""

    def _marks(self, image):
        if getattr(image, 'shape', None) != (720, 1280, 3) or image.dtype != np.uint8:
            return None
        # Ignore the separator, which shows the moving world through its background.
        digits = np.hstack((image[111:152, 566:625], image[111:152, 652:711])).min(axis=2)
        strokes = cv2.inRange(digits, 0, 150)
        for side in (slice(None, 59), slice(59, None)):
            if digits[:, side].std() < 45. or not 320 <= cv2.countNonZero(strokes[:, side]) <= 1000:
                return None
        return digits, strokes

    def current(self, image, now, score, goal, attempted):
        if attempted or game_lang() != 'cn':
            self.clear()
            return OCR_MOLE_GOAL.ocr_single_line(image)
        result = self.read(image, now, lambda: OCR_MOLE_GOAL.ocr_single_line(image))
        if result != (score, goal - score, goal):
            # Invalid reads and a potential point always need a fresh confirmation.
            self.clear()
        return result


def _clock_sample(image, limit):
    """MM:SS:hundredths, independent of the static centre slash and the 0/10 goal."""
    text = OCR_MOLE_CLOCK.ocr_single_line(image).replace(' ', '').replace('：', ':')
    if not re.fullmatch(r'\d{2}:[0-5]\d:\d{2}', text):
        return None
    minutes, seconds, hundredths = map(int, text.split(':'))
    left = minutes * 60 + seconds + hundredths / 100
    return left if 0 < left <= limit else None


# Plates are searched in this band around the character during a round, the buttons right of it left out
PLATE_BAND = (250, 90, 1030, 600)
PLATE_EVERY = 2.
PLATE_RECHECK = .6
# A minimap fix holds this long while no input was sent
FIX_HOLD = 1.


def _plates_near(image):
    """Kibo plates in the band around the character, none on the button cluster (FieldCombat.field_kibo_plates)."""
    x1, y1, x2, y2 = KIBO_GUARD_HUD
    return [plate for plate in kibo_plates(image, area=PLATE_BAND)
            if not (x1 <= plate.icon[0] <= x2 and y1 <= plate.icon[1] <= y2)]


def _protected(ui):
    return ui.field_special_kibo() is not None or bool(ui.field_kibo_plates()) or _close_plate(ui.device.image)


def _arrow_mask():
    return get_button(MG_MOLE_UNLOCKED).templates[0].image.min(axis=2) > 200


def _reticle_idle(image):
    """The idle lock button: four pure white arrow heads and the bright rim of its translucent disc.

    PL12056 19:14 and PL20015 19:11 stopped two seconds into the round on yellow grass and sand behind the
    disc. The luma template of the button scored below .91 on every recorded frame, the arrow heads kept
    81-100% of their pixels white and the rim stayed 7-25 levels brighter than the fill (7-10 over the pale
    wheat of PL20505 07:25). A selected target darkens the rim against a golden fill.
    """
    mask = _arrow_mask()
    x1, y1, x2, y2 = get_button(MG_MOLE_UNLOCKED).templates[0].area
    white = 0.
    for dy in (-2, -1, 0, 1, 2):
        for dx in (-2, -1, 0, 1, 2):
            patch = image[y1 + dy:y2 + dy, x1 + dx:x2 + dx]
            low = patch.min(axis=2)
            pixels = (low > 205) & (patch.max(axis=2) - low < 40)
            white = max(white, float(pixels[mask].mean()))
    if white < .6:
        return False
    patch = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2GRAY).astype(np.float32)
    return patch[_RIM].mean() - patch[_FILL].mean() >= 0.


def _locked(ui):
    """Distinguish a golden target lock from sunlight behind the transparent reticle.

    PL12055 09:43: the sand under the white icon matched the field gold threshold
    before the sign opened. The idle button keeps its white arrows and bright rim,
    the rim of a real lock is dark against the gold fill.
    """
    if not ui.is_field_locked_on():
        return False
    image = ui.device.image
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return True
    return not _reticle_idle(image)


def _riding(ui):
    """The saddle of the mount button turns yellow when riding, its middle included.

    PL12056 19:14 and PL20015 22:47 stood on foot over yellow grass and sand: 260-300 yellow pixels behind the
    white saddle (489-532 white, 0-3 yellow in the middle 30 px). Riding in the race recordings: 270-363 yellow
    in the middle, 156-210 white.
    """
    if not ui.is_mounted():
        return False
    image = ui.device.image
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return True
    x1, y1, x2, y2 = MOUNT_AREA
    r, g, b = cv2.split(image[y1 + 15:y2 - 15, x1 + 15:x2 - 15].astype(np.int16))
    return np.count_nonzero((r > 220) & (g > 180) & (b < 170) & (r - b > 60)) >= 100


def _at_sign(ui, spec, pos):
    fix = ui.minimap.update(ui.device.image, rotation=False)
    return (getattr(fix, 'local', True) and getattr(fix, 'plane', spec.plane) == spec.plane
            and fix.position is not None and fix.similarity >= 0.68 and fix.inlier >= 0.42
            and math.dist(fix.position, pos[:2]) <= 2.0)


def _view_hole(fix, holes):
    """Look towards the most nearby holes at once. This never selects a strike target."""
    nearby = []
    for point in holes:
        distance = math.dist(fix.position, point[:2])
        if .8 <= distance <= 8.:
            nearby.append((bearing(fix.position, point), distance, point))
    if not nearby:
        return None

    def rank(candidate):
        direction, distance, _ = candidate
        covered = sum(abs(angle_diff(direction, other[0])) <= 32 for other in nearby)
        return -covered, distance

    return min(nearby, key=rank)[2]


def _face_field(ui, sign, holes):
    """Without a stance, aim at the most nearby holes from the sign before reading it."""
    previous = None
    for _ in ui.loop(skip_first=False, timeout=3.):
        if not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM) or _protected(ui):
            return SKIP
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (fix.position is None or fix.similarity < .68 or fix.inlier < .42
                or math.dist(fix.position, sign[:2]) > 2.):
            previous = None
            continue
        if getattr(fix, 'camera', None) is None:
            # A missing cone only prevents panning. A confirmed sign is still readable.
            return None
        hole = _view_hole(fix, holes)
        if hole is None:
            return None
        error = angle_diff(bearing(fix.position, hole), fix.camera)
        if abs(error) <= 14:
            return None
        if (previous and previous[0] == hole and math.dist(fix.position, previous[1]) < .35
                and abs(angle_diff(fix.camera, previous[2])) < 6):
            logger.info(f'T24: facing the field from {fix.position}, yaw {fix.camera:.0f}°, error {error:+.0f}°')
            ui.joystick.camera_turn(max(-63., min(63., error)))
            ui._mg_settle(.7)
            return None
        previous = hole, fix.position, fix.camera
    return FAILED


def _failure_exit(image):
    """
    The failed round shifts the common CHALLENGE title and exit door down (PL12055).

    12056 22:19: over the blurred night forest the title matched .838 (below its .85) for 40 s while the door
    matched .966, and the round was left on the panel. Both have to match at their failure places, the title at .8.
    """
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return None
    header = get_button(MG_LINK_RESULT_HEADER).templates[0].match(image, similarity=.8, search=(547, 233, 733, 272))
    if not header:
        return None
    door = get_button(MG_CLOUD_RESULT_EXIT).templates[0].match(image, search=(342, 575, 435, 659))
    return tuple(door.button) if door else None


# Stars over the finished round panel, left to right
_STARS = ((540, 145), (640, 137), (737, 145))


def _lit_stars(image):
    """12055 09:15 at 4/10 (tier1 3): the left star gold (53% of its box), the other two dark (0%)."""
    lit = 0
    for x, y in _STARS:
        r, g, b = cv2.split(image[y - 22:y + 22, x - 22:x + 22].astype(np.int16))
        lit += np.count_nonzero((r > 220) & (g > 170) & (b < 150)) >= .25 * 44 * 44
    return lit


def _complete_exit(image):
    """
    The finished round: COMPLETE!! with 1-3 stars, 退出 and 重新开始 below. Reaching tier1 completes the round.

    12055 09:15 (4/10) showed it for 60 s while the round waited for a failure panel or the world: neither the
    failure layout (label and door 45 px lower) nor the generic door template (.73) matched. The door is
    translucent over the blurred field: 12055 00:07 (4/10) matched it at .779 for 50 s while the banner read
    .97-.98, so the banner alone stands for the panel and 退出 is where it always is.

    Returns:
        tuple: (exit button, lit stars), None without the panel
    """
    if getattr(image, 'shape', None) != (720, 1280, 3) or not get_button(MG_MOLE_COMPLETE).match(image):
        return None
    return tuple(get_button(MG_MOLE_RESULT_EXIT).button), _lit_stars(image)


def _after_complete(ui, spec, stars):
    """Back in the world, open the chests of the earned tiers. Only three stars are gold."""
    from tasks.explore.minigames.rewards import collect_result

    frames = Timer(1., count=1)
    again = Timer(EXIT_AGAIN).start()
    for _ in ui.loop(skip_first=False, timeout=10.):
        if ui.appear(POPUP_CONFIRM):
            return FAILED
        if not ui.is_in_main() or ui._mg_is_challenge_hud():
            frames.clear()
            if again.reached() and (page := _complete_exit(ui.device.image)):
                ui.device.click(ClickButton(page[0], name='T24_RESULT_EXIT'))
                again.reset()
        elif frames.start().reached():
            return collect_result(ui, spec, gold=stars == 3)
    return FAILED


def _check_countdown(ui, limit, now, previous):
    """Only a measured, advancing clock can keep a long T24 round alive."""
    left = _clock_sample(ui.device.image, limit)
    if left is None:
        return previous
    if previous and left < previous[1] and abs(now + left - sum(previous)) < 1.5:
        ui.device.stuck_record_clear()
    return now, left


def _counter_panel(image):
    """The opaque 00/10 counter under the round clock, two digits on each side of the slash."""
    return _MoleScore()._marks(image) is not None


def _round_hud(ui, spec):
    if not ui.appear(MG_MOLE_TIMER):
        return False
    if ui.appear(MG_MOLE_GOAL):
        return True
    # 12055 15:27: a villager and a brazier behind the translucent objective, the goal line scored .758 and
    # 挑战目标 .760 for the whole round while the clock (.996) and the opaque counter read every frame.
    if _counter_panel(ui.device.image):
        return True
    # PL20016: the field behind the objective stayed bright, scoring
    # .75–.78. Without the label even the countdown stopped updating.
    return (spec.id == 20016 and game_lang() == 'cn'
            and ui.appear(MG_SUBMAP_CHALLENGE_CHECK, similarity=.75)
            and ui.match_white(MG_MOLE_GOAL, threshold=190, similarity=.86))


def _clock_only(ui):
    """PL20267: one frame at 37.49 s lost the entire goal line. It can only extend observation."""
    return ui.appear(MG_MOLE_TIMER) and ui.appear(MG_SUBMAP_CHALLENGE_CHECK)


def wait_mole_end(ui, spec):
    """T24 stays in the field while the menu is hidden. BACK opens the logout prompt."""
    # PL20016: there were two completely blank transition frames between
    # the last timer and the failed panel. Keep ownership across the fade.
    if getattr(ui, '_mole_sign_read', None) != spec.id and not _round_hud(ui, spec) and not _clock_only(ui):
        return None
    try:
        return _wait_result(ui, spec)
    except GameStuckError:
        # A frozen round has no reliable exit. Do not retry with the
        # generic overlay handler, which can return to the login screen.
        logger.warning(f'T24 pl={spec.id}: no verified clock progress or result, leaving controls idle')
        return False
    finally:
        ui._mole_sign_read = None
        if getattr(ui, '_mole_follower', False) and ui.is_in_main():
            ui.follower_set(True)
            ui._mole_follower = False
        if getattr(ui, '_mole_lead', None) is not None and ui.is_in_main():
            ui.team_active_set(ui._mole_lead)
            ui._mole_lead = None


def _wait_result(ui, spec):
    logger.info(f'T24 pl={spec.id}: waiting for the active round to end without field inputs')
    limit = int(spec.parsed_params()['challengeTime'])
    next_sample = 0.
    clock = previous = None
    exited = getattr(ui, '_mole_exit_sent', None) == spec.id
    again = Timer(EXIT_AGAIN).start()
    sent_at = None
    stars = 0
    for _ in ui.loop(skip_first=False, timeout=8. if exited else limit + 14.):
        if ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD):
            return False
        if sent_at is not None and time.monotonic() - sent_at > 8.:
            return False
        if _round_hud(ui, spec) or _clock_only(ui):
            previous = None
            now = time.monotonic()
            if now >= next_sample:
                clock = _check_countdown(ui, limit, now, clock)
                next_sample = now + 4.
            continue
        if ui.is_in_main():
            if stars:
                # The chests of the earned tiers stand by the sign
                ui._mg_claim_all_rewards(spec, require_chest=True)
            return True
        if not exited or again.reached():
            page = _complete_exit(ui.device.image)
            button = page[0] if page else _failure_exit(ui.device.image)
            if button and previous == button:
                if page:
                    stars = page[1]
                    logger.info(f'T24 pl={spec.id}: round complete, {stars}/3 stars')
                ui._mole_exit_sent = spec.id
                ui.device.click(ClickButton(button, name='T24_RESULT_EXIT'))
                exited = True
                again.reset()
                sent_at = sent_at or time.monotonic()
            previous = button
    return False


class _Cone:
    """The camera bearing from the minimap cone, steadied over the readings since the last input.

    PL20505 07:25 and PL20267 19:08 read the cone of a still camera as 44° or 29°, 131° or 113°, a third of the
    frames on the wrong side. 15° moves a hole 5.6 m away by 150 px on the screen. 12055, 12056 and 20016 kept
    within 1°. 12055 10:05 read a frame every 0.5 s: waiting for three readings after each input cost 1-1.5 s of a
    2 s mole, use what there is.
    """

    KEEP = 5
    LEAST = 1

    def __init__(self):
        self.readings = []

    def reset(self):
        self.readings = []

    def update(self, camera):
        """
        Returns:
            float: Median of the readings since the last input
        """
        self.readings = (self.readings + [camera])[-self.KEEP:]
        if len(self.readings) < self.LEAST:
            return None
        offsets = sorted(angle_diff(c, camera) for c in self.readings)
        return (camera + offsets[len(offsets) // 2]) % 360.


class _Hold:
    """Walk to the stance and keep its camera. Every input here is a step or a camera drag, never an attack."""

    # Close enough to the stance, and to its camera bearing. 12055 09:14 stopped 0.6 m off and lost a 2 m hole.
    PLACE = .45
    # 20015 09:13: six walks ended 0.53 m from the stance, the camera stayed 166 deg off its bearing for the rest
    # of the round and no hole came into view. Out of steps this close, keep the camera all the same.
    CLOSE = 1.
    BEARING = 8.
    # What a turn does at first, per degree asked. The round measures its own
    GAIN = 1.
    # Steps and drags in a row before the stance counts as out of reach for this approach
    STEPS = 6
    TURNS = 4
    # A released run coasts on for about this long (MotionModel.COAST_RUN 1.5 m at 4.25 m/s)
    COAST = .35
    # A camera drag takes this long to come to rest
    SETTLE = .6

    def __init__(self, stance):
        self.stance = stance
        self.steps = 0
        self.turns = 0
        self.gain = self.GAIN
        self.turned = None
        self.coast = 0.

    def step(self, ui, spec, here, camera):
        """
        Args:
            here: (x, z) of the character
            camera: Steadied camera bearing

        Returns:
            bool: If an input was sent and the next frame is needed
        """
        stance = self.stance
        if stance is None:
            return False
        if time.monotonic() < self.coast:
            return True
        gap = math.dist(here, stance.point)
        if gap > self.PLACE and (self.steps < self.STEPS or gap > self.CLOSE):
            if self.steps >= self.STEPS:
                return False
            heading = bearing(here, stance.point) - camera - GotoController.CONE_OFFSET
            if self.steps == 0:
                logger.info(f'T24 pl={spec.id}: to the stance {stance.point}, {gap:.1f}m, '
                            f'watching {len(stance.watched)} holes from {stance.camera:.0f}°')
            run_pulse(ui.device, heading, gap)
            self.steps += 1
            self.turns = 0
            self.turned = None
            self.coast = time.monotonic() + self.COAST
            return True
        if gap <= self.PLACE:
            self.steps = 0
        error = angle_diff(stance.camera, camera)
        if self.turned is not None:
            before, drag = self.turned
            gain = angle_diff(camera, before) / drag if abs(drag) >= 4.2 else 0.
            if .36 <= gain <= 2.14:
                self.gain = gain
            self.turned = None
        if abs(error) <= self.BEARING or self.turns >= self.TURNS:
            return False
        drag = max(-63., min(63., error / self.gain))
        ui.joystick.camera_turn(drag)
        self.turns += 1
        self.turned = camera, drag
        # 20505 07:11: the frame right after a drag still showed the camera turning (88 -> 61 -> 33 -> 60 -> 88
        # over four drags), and the stance kept a camera 28 deg off for the whole round. Let it settle.
        self.coast = time.monotonic() + self.SETTLE
        return True

    def away(self):
        """After a strike the next approach starts over."""
        self.steps = 0
        self.turns = 0
        self.turned = None


class _Reach:
    """
    How far short of a mole a run stops, learnt from this round's own strikes: fight runs may leave any character
    in the lead, a whip scored from 3-4 m (20267 09:16), a spear thrust passed a mole 1.2 m to its side (20505
    16:44). Distances are those of the look right before the tap.
    """
    # Two misses in a row with the question still seen at the tap bring the stop closer by this much
    STEP = .4
    LEAST = .4

    def __init__(self):
        self.stop = STOP_SHORT
        self.misses = 0

    def hit(self, gap):
        self.misses = 0
        if gap is not None and gap - .2 > self.stop:
            self.stop = min(STOP_MAX, gap - .2)
            return True
        return False

    def miss(self, gap, seen):
        if not seen or gap is None:
            return False
        self.misses += 1
        if self.misses >= 2 and self.stop > self.LEAST:
            self.stop = max(self.LEAST, self.stop - self.STEP)
            self.misses = 0
            return True
        return False


class _Pace:
    """
    Where a frame of the running round goes, logged when it ends: the screenshot (from the end of one frame's
    decision to the start of the next) and the reading (from the frame to its decision).
    """

    def __init__(self, spec):
        self.spec = spec
        self.capture = []
        self.read = []
        # Swings that scored, met nothing, hit a decoy; runs that found the question gone
        self.hits = self.misses = self.decoys = self.gone = 0

    def frames(self, loop):
        """`loop` with the time between the end of one frame and the start of the next recorded."""
        end = None
        for state in loop:
            if end is not None:
                self.capture.append(time.monotonic() - end)
            yield state
            end = time.monotonic()

    def add(self, start):
        self.read.append(time.monotonic() - start)

    @staticmethod
    def _summary(spent):
        spent = sorted(spent)
        n = len(spent)
        return (f'median {spent[n // 2]:.2f}s, 90% {spent[min(n - 1, n * 9 // 10)]:.2f}s, max {spent[-1]:.2f}s, '
                f'{sum(t > 1. for t in spent)} over 1 s')

    def report(self):
        if not self.read:
            return
        capture = self._summary(self.capture) if self.capture else '-'
        logger.info(f'T24 pl={self.spec.id}: {len(self.read)} frames read in {self._summary(self.read)}; '
                    f'screenshots {capture}')
        logger.info(f'T24 pl={self.spec.id}: swings {self.hits} hit, {self.misses} missed, {self.decoys} decoy; '
                    f'{self.gone} runs found the question gone')


def _play(ui, spec, holes, stance=None):
    """The normal world menu disappears while the timed HUD owns the screen."""
    pace = _Pace(spec)
    try:
        return _rounds(ui, spec, holes, stance, pace)
    finally:
        pace.report()


def _rounds(ui, spec, holes, stance, pace):
    """The round from its first frame to its result page."""
    params = spec.parsed_params()
    goal = int(params['tier3'])
    limit = int(params['challengeTime'])
    tiers = [int(params[key]) for key in ('tier1', 'tier2', 'tier3') if params.get(key, '').isdigit()]
    score = 0
    # When the result panel first showed
    panel = None
    digits = _MoleScore()
    cone = _Cone()
    hold = _Hold(stance)
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    previous = None
    # (time, hole, gap, seen) of the last strike, until the score moves or the mole has dug back in
    struck = None
    strikes = 0
    reach = _Reach()
    # Since when a kibo plate, an enemy bar, a mount or a flight shows
    blocked = None
    locked = None
    releases = 0
    landing = None
    plate = False
    plates_due = 0.
    # The last minimap fix and until when it holds, cleared by every input
    held = None
    fix_due = 0.
    next_sample = time.monotonic() + 4.
    clock = None
    end_frames = Timer(1., count=1)
    # The panel shows up to 10 s after the clock ends, the round started a few seconds before this
    for _ in pace.frames(ui.loop(skip_first=False, timeout=limit + 20)):
        if ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD) or ui.is_field_combat():
            return FAILED
        if not _round_hud(ui, spec):
            digits.clear()
            if _clock_only(ui):
                previous = None
                end_frames.clear()
                now = time.monotonic()
                if now >= next_sample:
                    clock = _check_countdown(ui, limit, now, clock)
                    next_sample = now + 4.
                continue
            page = _complete_exit(ui.device.image)
            if page:
                panel = panel or time.monotonic()
                # 20016 09:12: the stars light one after another, two readings of 0 came before them at 6/8
                if page[1] == 0 and time.monotonic() - panel < 3.:
                    previous = None
                    continue
                if previous == ('complete', page):
                    button, stars = page
                    stars = max(stars, sum(score >= tier for tier in tiers))
                    logger.info(f'T24 pl={spec.id}: round complete at {score}/{goal}, {stars}/3 stars '
                                f'after {strikes} strikes')
                    ui._mole_exit_sent = spec.id
                    ui.device.click(ClickButton(button, name='T24_RESULT_EXIT'))
                    return _after_complete(ui, spec, stars)
                previous = ('complete', page)
                continue
            button = _failure_exit(ui.device.image)
            if button and previous == ('failed', button):
                logger.info(f'T24 pl={spec.id}: failed round at {score}/{goal} after {strikes} strikes, '
                            f'exiting without retry')
                ui._mole_exit_sent = spec.id
                ui.device.click(ClickButton(button, name='T24_RESULT_EXIT'))
                ui._mg_settle(.8)
                return FAILED
            previous = ('failed', button) if button else None
            if not ui.is_in_main() or ui._mg_is_challenge_hud():
                end_frames.clear()
            elif end_frames.start().reached():
                if score >= goal:
                    from tasks.explore.minigames.rewards import collect_result

                    return collect_result(ui, spec, gold=True)
                return FAILED
            continue
        end_frames.clear()
        now = time.monotonic()
        if now >= next_sample:
            # The 70–90 s round outlasts the device's 60 s wait limit. Require real
            # countdown progress at wall-clock speed even while waiting for a score.
            next_sample = now + 4.
            clock = _check_countdown(ui, limit, now, clock)
        image = ui.device.image
        # The arrow is not needed here: 59 ms instead of 316 ms on the 12055 16:11 frames. Standing still between
        # inputs, the place and the cone stay: keep the fix for up to a second (109 ms a read on 12056 frames).
        if held is None or now >= fix_due:
            held = ui.minimap.update(image, rotation=False)
            fix_due = now + FIX_HOLD
        fix = held
        if (fix.position is None or fix.similarity < .68 or fix.inlier < .42 or fix.camera is None
                or not getattr(fix, 'local', True) or getattr(fix, 'plane', spec.plane) != spec.plane):
            continue
        if landing is not None:
            # Where the run and the dash ended, to tune them
            logger.info(f'T24 pl={spec.id}: after the strike {math.dist(fix.position, landing[:2]):.1f}m '
                        f'from the hole')
            landing = None
        if ui.field_special_kibo() is not None or _close_plate(image):
            return SKIP
        # The plate search took 262 ms a frame (12055 16:11), 123 ms on 12056 18:42 with a frame every 0.6-0.8 s.
        # Look in the band around the character every 2 s, again after 0.6 s while one shows; a special kibo or a
        # close ring still ends the round on sight.
        if now >= plates_due:
            plate = bool(_plates_near(image))
            plates_due = now + (PLATE_RECHECK if plate else PLATE_EVERY)
        # PL12055 01:53: a firefly in the night forest matched the plate icon at .70-.72 for about a second and
        # ended the round. 16:11: two seconds after a strike, among slash effects and a red -2, an enemy, mount
        # or flight check fired once and ended a running round. Hold every input while one shows, end the round
        # on one that stays 2 s.
        alarm = ('kibo plate' if plate else 'enemy bar' if enemy_bars(image) else 'mount' if _riding(ui)
                 else 'flight' if ui.is_flying() else None)
        if alarm:
            blocked = blocked or now
            if now - blocked > 2.:
                logger.info(f'T24 pl={spec.id}: {alarm} for 2 s, stopping without a strike')
                return SKIP
            continue
        blocked = None
        if _locked(ui):
            # Our own strike may lock on to the mole it hit: wait that out. 20016 07:07: the golden quest marker
            # (778m) drifted over the lock button for one frame and ended the round; hold, end on a lock that stays.
            if struck is not None and now - struck[0] < 2.5:
                continue
            locked = locked or now
            if now - locked > 2.:
                # 20015 11:41: the lock showed from before the reading on, no plate, enemy bar or kibo in view, and
                # ended the round 3 s in. A tap on the lock button lets it go; one that stays after two ends it.
                if releases < 2:
                    logger.info(f'T24 pl={spec.id}: target lock for 2 s with nothing in view, releasing it')
                    ui.field_tap(FIGHT_LOCKON)
                    fix_due = 0.
                    releases += 1
                    locked = now
                    continue
                logger.info(f'T24 pl={spec.id}: target lock for 2 s without a strike, stopping')
                return SKIP
            continue
        locked = None
        current, _, total = digits.current(image, now, score, goal, struck is not None)
        if total != goal or current > goal:
            # An unread counter says nothing about the moles: 12056 22:13 read it wrong for 35 s and never
            # looked for one again. Keep the score and play on.
            previous = None
            current = score
        if current != score:
            # A decoy hit takes 2 points off. Two equal readings in a row move the score either way.
            if previous == ('score', current):
                logger.info(f'T24 pl={spec.id}: score {score} -> {current}/{goal}')
                ui._mole_best = max(getattr(ui, '_mole_best', 0), current)
                if current > score:
                    pace.hits += 1
                else:
                    pace.decoys += 1
                ui.device.stuck_record_clear()
                if struck is not None and current > score and reach.hit(struck[2]):
                    logger.info(f'T24 pl={spec.id}: scored from {struck[2]:.1f}m, runs stop {reach.stop:.1f}m short')
                score = current
                previous = None
                struck = None
            else:
                previous = ('score', current)
            continue
        previous = None
        if score >= goal:
            continue
        if struck is not None:
            # The strike returns after its last tap. A hit shows +1 on the counter well within this.
            if now - struck[0] < .8:
                continue
            logger.info(f'T24 pl={spec.id}: no point for the strike at {struck[1][:2]}')
            pace.misses += 1
            if reach.miss(struck[2], struck[3]):
                logger.info(f'T24 pl={spec.id}: two misses on a seen question, runs stop {reach.stop:.1f}m short')
            struck = None
        camera = cone.update(fix.camera)
        if camera is None:
            continue
        floor = _floor(mesh, fix.position) if mesh is not None else None
        # 12055 10:05: a mole at 2.6 m showed its question from 10:05:03.6 to 10:05:05.7, the strike after a
        # second reading left at 10:05:05.2 and met MISS. Strike on the first reading of the nearest one in reach:
        # every reading over 13 recordings was a live mole, a decoy has no question mark.
        # 20267 07:10 and 09:17: a question over the hole 9 m off, in line with a near hole, was read for the near
        # one while the far hole was left out of the reading; the run met the decoy at the near hole (-2). Every
        # hole in view competes for a question mark, only then the ones out of reach are dropped.
        # The run covers the same metres whatever the stop: a lead that scored from 2 m off reaches moles 7.5 m away
        # (20:09 turn: 16 of 18 swings scored, 5-7 moles in reach a round; 12056's hole 9 m off showed 5 times)
        moles = [m for m in visible_moles(image, fix.position, camera, holes, floor)
                 if m[0] <= REACH - STOP_SHORT + reach.stop]
        pace.add(now)
        if moles:
            # A mole shows for 1-2 s: a reading older than 1 s is not run at. 12056 18:42:49-50 lost a mole 2.5 m
            # off this way, the reading now tries only the glyph sizes a hole's distance allows (93 -> 57 ms).
            late = time.monotonic() - now
            if late > 1.:
                logger.info(f'T24 pl={spec.id}: reading of {moles[0][1][:2]} dropped, the frame took {late:.1f}s')
                continue
            if ui.field_special_kibo() is not None or ui.is_field_combat():
                continue
            dist, hole, _, column = moles[0]
            # Aim by where the mole stands on the screen: the minimap cone was 0-12 deg off from view to view
            heading = screen_angle(column, dist)
            logger.info(f'T24 pl={spec.id}: strike the mole at {hole[:2]}, {dist:.1f}m, {heading:+.0f}° '
                        f'(cone {angle_diff(bearing(fix.position, hole), camera):+.0f}°)')
            run_and_strike(ui.device, heading, dist, taps=0, stop=reach.stop)
            landing = hole
            cone.reset()
            hold.away()
            fix_due = 0.
            gone, facing, gap, seen = _look_before_tap(ui, spec, hole, mesh)
            if gone:
                pace.gone += 1
                continue
            strike_tap(ui.device, facing)
            struck = time.monotonic(), hole, gap, seen
            strikes += 1
            continue
        if time.monotonic() - now <= .55 and hold.step(ui, spec, fix.position, camera):
            cone.reset()
            fix_due = 0.
    return FAILED


def _look_before_tap(ui, spec, hole, mesh):
    """
    A look between the run and the tap.

    20505 09:09 swung beside a decoy sapling and lost 2 points with the hit: no tap when the mole the run went for
    has dug in. 16:44: three runs ended 1.2-1.3 m from the mole with it beside the character, the spear thrust
    went straight on (MISS); the tap now faces the hole from where the run ended.

    Returns:
        tuple: (gone, heading, gap, seen): gone means no tap; heading is the joystick angle to the hole or None;
            gap the metres to the hole or None; seen if its question mark was still read
    """
    image = ui.device.screenshot()
    fix = ui.minimap.update(image, rotation=False)
    if (fix.position is None or fix.camera is None or fix.similarity < .68 or fix.inlier < .42
            or getattr(fix, 'plane', spec.plane) != spec.plane):
        return False, None, None, False
    floor = _floor(mesh, fix.position) if mesh is not None else None
    verdict = question_left(image, fix.position, fix.camera, hole, floor)
    if verdict is False:
        logger.info(f'T24 pl={spec.id}: the question at {hole[:2]} has gone, no swing')
        return True, None, None, False
    gap = math.dist(fix.position, hole[:2])
    if gap < .4:
        return False, None, gap, verdict is True
    return False, bearing(fix.position, hole) - fix.camera - GotoController.CONE_OFFSET, gap, verdict is True


def _step_off_sign(ui, spec, sign, holes):
    """
    Walk to the place in front of the board where 阅读 showed before, 1.2 m from it towards the field.

    Every 12055 arrival was a flight with a drop landing. 阅读 showed at 1.1 m west (09:13) and 1.5 m north of the
    board (10:04); not at 0.3 m (12:04) nor at 1.5 m east (14:14), where the first version of this step then
    walked 1.2 m on towards the field, 2.3 m from the board and out of the 2 m the reading allows.
    """
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (fix.position is None or fix.camera is None or fix.similarity < .68 or fix.inlier < .42
            or math.dist(fix.position, sign[:2]) > 2.):
        return False
    centre = (sum(h[0] for h in holes) / len(holes), sum(h[1] for h in holes) / len(holes))
    away = math.dist(sign[:2], centre)
    front = (sign[0] + 1.2 * (centre[0] - sign[0]) / away, sign[1] + 1.2 * (centre[1] - sign[1]) / away)
    gap = math.dist(fix.position, front)
    if gap < .3:
        return False
    heading = bearing(fix.position, front) - fix.camera - GotoController.CONE_OFFSET
    logger.info(f'T24 pl={spec.id}: no 阅读 at the board from {fix.position}, to its front {front}, {gap:.1f}m')
    run_pulse(ui.device, heading, gap)
    return True


def observe_mole(ui, spec):
    """Only start on a known entry. A world-space yellow patch cannot identify a live target."""
    ui._mole_sign_read = ui._mole_exit_sent = None
    entries = spec.objects_by_spawner(6040761)
    holes = spec.objects_by_spawner(6040770)
    params = spec.parsed_params()
    if (len(entries) != 1 or not holes or not spec.objects_by_spawner(6040760)
            or not all(params.get(key, '').isdigit() for key in ('tier3', 'challengeTime'))):
        return SKIP
    sign = spec.object_world_pos(entries[0])
    ui._mg_dismount()
    if not ui.is_in_main() or ui.is_field_combat() or _protected(ui):
        return SKIP
    if not ui._mg_move_to(spec.plane, sign, threshold=1.65, allow_fly=False, timeout=18.):
        return FAILED
    # 12056 00:11-00:12: the follower kibo hovered right of the character over the near holes and hid their
    # question marks. Put it away for the round, as the camp visits do.
    follower = ui.follower_state() == 'out'
    if follower:
        ui.follower_set(False)
    lead = _lead_swap(ui, spec)
    try:
        return _read_and_play(ui, spec, sign, holes)
    finally:
        if follower:
            _follower_back(ui, spec)
        _lead_back(ui, spec, lead)


# The lead played in a round: 末音's single sword against 兰香子's reaching ice shades, which met decoys beside
# the mole (12056 22:19). The coordinator compares their decoy counts; None plays whoever leads.
MOLE_LEAD = '末音'
# The side portraits of the world HUD, top and bottom, read by their colours against the battle HUD portraits of
# the owned characters in the kit table: on the 12-16 recordings the right member scored .62-.93 and led the next
# by .1 or more, except 莉莉 and 枫糖 (both fair-haired, .02 apart): those read as nobody
SIDE_FACES = ((1150, 175, 1210, 228), (1150, 245, 1210, 298))
FACE_MIN, FACE_MARGIN = .6, .08


def _face_hist(bgr, mask=None):
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1], mask, [18, 8], [0, 180, 0, 256])
    cv2.normalize(hist, hist)
    return hist


@lru_cache(maxsize=1)
def _faces():
    from tasks.combat.keywords.classes import CharacterKit
    import tasks.combat.keywords.kit  # noqa: F401

    out = {}
    for kit in CharacterKit.instances.values():
        if not kit.portraits:
            continue
        icon = imread(kit.portraits[0][1], cv2.IMREAD_UNCHANGED)
        if icon is None or icon.shape[2] != 4:
            continue
        # The head and shoulders, as the HUD shows them
        icon = icon[:80]
        out[kit.cn] = _face_hist(icon[:, :, :3], (icon[:, :, 3] > 128).astype(np.uint8))
    return out


def _side_members(image, roster=None):
    """
    Args:
        roster: Names of the characters owned (TeamSet's team file), None for every kit

    Returns:
        list[str | None]: Names of the side members, top to bottom, None where no face stands out
    """
    faces = {name: face for name, face in _faces().items() if roster is None or name in roster}
    out = []
    for x1, y1, x2, y2 in SIDE_FACES:
        hist = _face_hist(cv2.cvtColor(np.ascontiguousarray(image[y1:y2, x1:x2]), cv2.COLOR_RGB2BGR))
        scores = sorted(((cv2.compareHist(hist, face, cv2.HISTCMP_CORREL), name)
                         for name, face in faces.items()), reverse=True)
        top = scores[0] if scores else (0., None)
        second = scores[1][0] if len(scores) > 1 else 0.
        out.append(top[1] if top[0] >= FACE_MIN and top[0] - second >= FACE_MARGIN else None)
    return out


def _lead_swap(ui, spec):
    """
    Put MOLE_LEAD on the field with its side portrait, no preset changed.

    Returns:
        int | None: The slot that led before, to go back to after the round, None if nothing was swapped
    """
    if MOLE_LEAD is None:
        return None
    sides = ui.team_side_slots()
    name = getattr(getattr(ui, 'config', None), 'config_name', None)
    team = ConfigFile(name, 'team').load() if isinstance(name, str) else {}
    roster = [n for n, level in (team.get('roster') or {}).items() if level > 1] or None
    names = _side_members(ui.device.image, roster)
    active = ui.team_active_slot(sides)
    logger.info(f'T24 pl={spec.id}: side members {names} in slots {sides}, slot {active} leads')
    if MOLE_LEAD not in names or active is None:
        return None
    slot = sides[names.index(MOLE_LEAD)]
    if slot is None or not ui.team_active_set(slot):
        return None
    logger.info(f'T24 pl={spec.id}: {MOLE_LEAD} (slot {slot}) leads the round instead of slot {active}')
    return active


def _lead_back(ui, spec, previous):
    """The slot that led before the round, now or after the round's result."""
    if previous is None:
        return
    if ui.is_in_main() and not _round_hud(ui, spec):
        ui.team_active_set(previous)
        ui._mole_lead = None
    else:
        ui._mole_lead = previous


def _follower_back(ui, spec):
    """Bring the follower back in the world; a round still on leaves it to the wait after it."""
    if ui.is_in_main() and not _round_hud(ui, spec):
        ui.follower_set(True)
        ui._mole_follower = False
    else:
        ui._mole_follower = True


def _stance_record(ui):
    """config/<name>.mole_stance.json: the best score each stance reached, {"20015": {"476.7,628.6,116": 2}}"""
    name = getattr(getattr(ui, 'config', None), 'config_name', None)
    return ConfigFile(name, 'mole_stance') if isinstance(name, str) else None


def _remember_stance(ui, spec, record, stance):
    """Keep the best score a stance reached in a round, decoy losses at the end left out."""
    best = getattr(ui, '_mole_best', 0)
    if record is None or stance is None:
        return
    data = record.load()
    scores = data.setdefault(str(spec.id), {})
    key = stance_key(stance)
    if best > scores.get(key, -1):
        scores[key] = best
        record.save(data)
        logger.info(f'T24 pl={spec.id}: stance {key} reached {best}')


def _read_and_play(ui, spec, sign, holes):
    from tasks.explore.minigames.runner import find_safe_interact_row

    positions = [spec.object_world_pos(o) for o in holes]
    record = _stance_record(ui)
    scores = record.load().get(str(spec.id), {}) if record is not None else {}
    stance = stance_for(spec.plane, tuple(sign), tuple(positions), scores) if ui._has_nav_context() else None
    if stance is None:
        stopped = _face_field(ui, sign, positions)
        if stopped:
            return stopped
    previous = False
    quiet = time.monotonic()
    stepped = False
    plate = None
    for _ in ui.loop(skip_first=False, timeout=9.):
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat():
            return FAILED
        if ui.field_special_kibo() is not None or _close_plate(ui.device.image):
            return SKIP
        # 12-16 11:38 and 11:40: at 20505 and 12056 sparkles by blue crystals and the 阅读 row matched the plate
        # icon at .71 on one frame each and the round was given up. Read nothing while a plate shows, give up on
        # one that stays 2 s.
        if ui.field_kibo_plates():
            plate = plate or time.monotonic()
            if time.monotonic() - plate > 2.:
                logger.info(f'T24 pl={spec.id}: kibo plate at the board for 2 s, skipping')
                return SKIP
            previous = False
            continue
        plate = None
        row = find_safe_interact_row(ui.device.image, keywords=('阅读',))
        valid = bool(row and row[0] == '阅读' and _at_sign(ui, spec, sign))
        if previous and valid:
            ui._mole_sign_read = spec.id
            ui.device.click(row[1])
            break
        previous = valid
        if row:
            quiet = time.monotonic()
        elif not stepped and time.monotonic() - quiet > 2.5 and _step_off_sign(ui, spec, sign, positions):
            stepped = True
            previous = False
            quiet = time.monotonic()
    else:
        # 12:04 and 14:14: next to the board, no interaction row at all. 12-21 23:59:23 20268: 阅读 came once, then
        # a wild Lv.51 kibo hit the character off the board. Go round it for the row; what attacks is left, not fought.
        from tasks.explore.minigames.prompt import open_prompt

        if not open_prompt(ui, spec, sign, ('阅读',)):
            logger.warning(f'T24 pl={spec.id}: the board offers no 阅读')
            ui._mg_diag(spec, 'no_read')
            return FAILED
        ui._mole_sign_read = spec.id

    # PL12055: the normal menu and quest list are still visible during the 3-2-1 banner.
    frames = 0
    blocked = False
    for _ in ui.loop(skip_first=False, timeout=17.):
        if ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD) or ui.is_field_combat():
            return FAILED
        if ui.field_special_kibo() is not None:
            return SKIP
        if ui.field_kibo_plates() or _close_plate(ui.device.image):
            # Do not move or strike on a plate, even a single frame. A transient
            # plate during the countdown must not hand the game to overlay recovery.
            if not blocked:
                logger.info(f'T24 pl={spec.id}: waiting for a clear field after reading')
            blocked = True
            frames = 0
            continue
        blocked = False
        active = ((ui.appear(MG_CHALLENGE_CHECK) and ui.appear(MG_EXIT)) or ui.appear(MG_SUBMAP_CHALLENGE_CHECK)
                  or (ui.appear(MG_MOLE_TIMER) and _counter_panel(ui.device.image)))
        frames = frames + 1 if active else 0
        if frames == 2:
            logger.info(f'T24 pl={spec.id}: challenge HUD after reading sign, {len(holes)} holes')
            ui._mg_diag(spec, 'mole_hud')
        if frames >= 2 and _round_hud(ui, spec):
            # A mole shows its question for about 2 s: read every 0.1 s, not the default 0.3 s
            ui.device.screenshot_interval_set(.1)
            ui._mole_best = 0
            try:
                return _play(ui, spec, positions, stance)
            finally:
                ui.device.screenshot_interval_set()
                _remember_stance(ui, spec, record, stance)
    return SKIP if blocked else FAILED
