"""
A fight by hand at the speed of the screen (astra's combat design 2026-12-04, rank 1): one look every ~0.2 s instead of
one a second, one input at a time instead of blind bursts of three attacks (660 ms), the ultimate and the kibo special
as soon as their rings are full, each one acknowledged by its ring draining (a tap that the game did not take is tried
again), and a record of the fight for measuring it: the game clock, the wave, the bar of the boss, the COMBO DAMAGE of
the HUD.

    in the manual branch of Combat.combat_execute:
        self.control_reset()        # when the fight by hand starts
        self.control_step(bars)     # each look
        self.control_release()      # when it ends, whatever the end (a held finger is lifted)

On top of it, the kits of the team as the game shows it (rank 2), for any team:
- who is on the field: the slot badges of the HUD and the skill icon on the button (identity.py), the team learned by
  visiting each slot once at the start of the fight
- what its kit asks for, from the game data of that character (profile.py): its skill when the button shows it ready
  (acknowledged by the icon going dark, charges counted), attacks right after a skill or an entry that derive a
  follow-up, a support fielded when its buff ran out and out again after its skill, the first damage dealer of the
  team kept on the field and the others visiting for their entry and skill while it cools down
- a member not identified keeps the whole fight on the generic rotation (a switch every 25 s, the skill on a timer),
  logged
"""
import csv
import math
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.combat.objective.asset import FIGHT_JOINT
from module.base.button import get_button
from module.device.control import TouchBuilder
from module.ocr.ocr import Digit, Ocr
from tasks.combat.identity import TeamLearner, skill_icons
from tasks.combat.profile import CharacterProfile, character_profile
from tasks.combat.rotation import (
    MemberRotation,
    RotationProfile,
    RotationRunner,
    RotationState,
    get_builtin_rotation,
    load_rotation_yaml,
    member_rotation,
)

# Seconds between two looks, the screenshot of this device takes ~0.2 s
CONTROL_INTERVAL = 0.2
# The attack: 'tap' one tap a look, 'hold' a finger kept on the button (a held attack: heavy attacks, an empowered
# character chains its normal and special heavy attacks by itself)
CONTROL_ATTACK = 'tap'
# MaaTouch contact of a held attack: 0 is taps, 1 the joystick, 2 the camera (tasks/map/control/joystick.py)
CONTACT_ATTACK = 3
# A tap: finger down this long
TAP_DOWN_MS = 40
# The ultimate (星决技, FIGHT_ULTIMATE): its ring is full when the energy is (r 36; 塑流 V full 1.00, spent 0.08)
ULTIMATE_RING = ((901, 583), 36)
# An action waits this long for the game to take it (its ring drains), then is tried once more
ACK_TIMEOUT = 1.2
# After a second failed try, the action rests this long
ACK_REST = 3.
# The HUD of a dungeon stage (日渡尘影 and commissions): game clock, wave objective, the COMBO DAMAGE aggregate
OCR_TIMER = (582, 110, 700, 144)
OCR_WAVE = (20, 244, 200, 275)
OCR_DAMAGE = (470, 316, 600, 348)
# Seconds between two reads of the texts, they change slowly and OCR takes 60-100 ms
READ_TIMER = 1.
READ_WAVE = 2.
READ_DAMAGE = 1.
# A record of each fight by hand
CONTROL_LOG = './log/combat'
# Who is on the field: the slot badges are read every look (a change counts on two looks that agree), the skill icon
# votes for the member of the slot on every look until it is known, then once a second
IDENTIFY_INTERVAL = 1.
# The skill of a member not identified yet waits this long after it came, then goes on the generic timer
IDENTIFY_WAIT = 1.5
# Attack taps right after a skill that derives a follow-up from an attack during it
# (末音 「施放过程中，再次按攻击键可派生追击」), and after an entry that does (「施放星携技后普攻，可派生追击」)
FOLLOWUP_WINDOW = 1.2
# The skill button of the member on the field, its glyph lit share against the share of its ready icon (identity.py):
# below DIM it cools down with no charge, from BRIGHT it is ready or has a charge left, in between the casts and the
# cooldown of the data decide. Measured on 塑流 VI (12-04): ready 0.86-1.0, a charge left 0.85-0.89, just cast
# 0.1-0.3 rising to 0.8 a second before ready
SKILL_DIM = 0.7
SKILL_BRIGHT = 0.84
# The ready share of an icon not seen ready yet is taken as at least this (ready icons measure 0.65-0.85)
SKILL_LEVEL_FLOOR = 0.5
# A skill tap is taken when the reading drops this much within ACK_TIMEOUT (末音 two charges to one: 0.96 to 0.87).
# A skill cut-in hides the HUD: without a reading the tap waits up to SKILL_ACK_HIDDEN for one
SKILL_ACK_DROP = 0.06
SKILL_ACK_HIDDEN = 4.
# No reading below this match of the member's own icon: an effect or an animation over the button (its icon scores
# 0.46-0.88, ready or dark)
SKILL_READ_SCORE = 0.35
# Seconds between two skill taps of a member
SKILL_GAP = 1.5
# A member stays this long on the field before a planned switch (the HUD refuses a switch for a moment after the last)
FIELD_STAY = 2.
# A switch is taken when the slot on the field changes within this, tried twice, then the slot rests REFUSED_REST
SWITCH_ACK = 1.5
REFUSED_REST = 10.
# A support leaves the field this long after its skill was taken, at the latest after SUPPORT_MAX
SUPPORT_STAY = 1.
SUPPORT_MAX = 5.
# A second damage dealer visits for its entry, its skill and their follow-ups while the main one cools down, if the
# main one has this long to wait for its skill; it leaves when its skill has no charge, at the latest after VISIT_MAX
VISIT_WAIT = 4.
VISIT_MAX = 6.
# No planned switch this long after an ultimate was taken: its animation. An ultimate that gives the character a state
# (profile.ultimate_state, 涂山小玉 「与君结缘」 10 s) keeps it on the field for the state, unless a switch keeps it
ULTIMATE_STAY = 2.
# Holding attack during such a state ends this long before it (its last attacks are not cut by the switch after it)
STATE_MARGIN = 0.5
# Attack held after a skill that derives a heavy attack from a hold (涂山小玉: 「星鸣技后长按攻击键，可派生特殊重击」)
SKILL_HOLD_WINDOW = 1.2
# Off the field a member charges at about this share a second: 塑流 VI 12-04, its ring when it left and when it came
# back, median of the returns not yet full 3.8 %/s (a full ring in ~26 s). That ring was the kibo's (the ultimate and
# kibo buttons were swapped until 12-19); the record keeps both rings (ult_fill, kibo_fill) to measure the ultimate's.
# Live 12-19 银光闪闪 I: with no enemy left the ultimate ring of the one on the field stayed at 0.12 for 30 s (no
# charge without hits)
BENCH_CHARGE = 0.035
# A member predicted full this long off the field comes in for its ultimate
BENCH_FULL = 2.
# The team is learned by visiting each slot, a member is identified within a second of coming. A slot not identified
# after SCOUT_STAY on the field keeps the fight on the generic rotation
SCOUT_STAY = 3.5
# Seconds between gentle basic-attack taps while throttling a WorldBoss down toward catch_hp
THROTTLE_TAP_PAUSE = 0.6
# HP of the member on the field under which it may still be swapped out while a boss is weakened gently
THROTTLE_SWAP_HP = 0.2
# Central combat arena ROI for red/gold enemy attack telegraph flashes (excludes HUD bars, timer, portraits, skills)
TELEGRAPH_ROI = (280, 145, 920, 540)
TELEGRAPH_MIN_AREA = 350
TELEGRAPH_MAX_AREA = 12000
TELEGRAPH_MIN_DIM = 14
TELEGRAPH_MAX_ASPECT = 3.5
TELEGRAPH_MIN_FILL = 0.25
# Cooldowns (seconds) after reacting to a telegraph so consecutive frames of the same flash never spam inputs
TELEGRAPH_EVADE_COOLDOWN = 1.2
TELEGRAPH_COUNTER_COOLDOWN = 1.5
# Boss invulnerability / HP-lock detection: boss HP strictly flat for >= 2.5 s while hits are landing.
# Auto-releases for a probe window after HP_LOCK_MAX_SECONDS (6.5 s total = 4.0 s hold) so a mobile
# charging World Boss (e.g. 猎燃狂鲨 / 炎鬃霸主) that dashed out of melee range never deadlocks skills/bursts.
HP_LOCK_SECONDS = 2.5
HP_LOCK_MAX_SECONDS = 6.5
HP_LOCK_REENTRY_COOLDOWN = 12.0
HP_LOCK_EPSILON = 1e-4
HP_LOCK_MIN_HITS = 2
OFFENSIVE_ACTIONS = frozenset({'attack', 'hold', 'followup', 'skill', 'ultimate', 'kibo', 'counter'})
# Top boss break / stagger toughness gauge directly under BOSS_HP_BAR (calibrated on field_elite.webp & hp_blue.webp)
BOSS_BREAK_BAR = (434, 71, 845, 74)
BOSS_BROKEN_THRESHOLD = 0.08
# Elemental mark orbs directly above the player's HP bar (calibrated on abyss_v_wave2.webp & hp_blue.webp)
ELEMENT_MARK_AREA = (540, 610, 750, 646)
ELEMENT_MARK_PRIMED_COUNT = 3

_TELEGRAPH_KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))


def _qualifying_flash_area(mask):
    """
    Return the largest qualifying compact flash cluster area in ``mask``, or 0 if none qualifies.
    Filters out 1-2 px sparks, thin horizontal HP bars, lock-on reticles, and full-screen washes.
    """
    if cv2.countNonZero(mask) < TELEGRAPH_MIN_AREA:
        return 0
    cleaned = cv2.morphologyEx(mask, cv2.MORPH_OPEN, _TELEGRAPH_KERNEL)
    if cv2.countNonZero(cleaned) < TELEGRAPH_MIN_AREA:
        return 0
    n, _, stats, _ = cv2.connectedComponentsWithStats(cleaned)
    best = 0
    for i in range(1, n):
        w = int(stats[i, cv2.CC_STAT_WIDTH])
        h = int(stats[i, cv2.CC_STAT_HEIGHT])
        area = int(stats[i, cv2.CC_STAT_AREA])
        if not (TELEGRAPH_MIN_AREA <= area <= TELEGRAPH_MAX_AREA):
            continue
        if w < TELEGRAPH_MIN_DIM or h < TELEGRAPH_MIN_DIM:
            continue
        aspect = w / h if w >= h else h / w
        if aspect > TELEGRAPH_MAX_ASPECT:
            continue
        if area / float(w * h) < TELEGRAPH_MIN_FILL:
            continue
        if area > best:
            best = area
    return best


_TELEGRAPH_RED_LO = np.array((230, 0, 0), dtype=np.uint8)
_TELEGRAPH_RED_HI = np.array((255, 104, 125), dtype=np.uint8)
_TELEGRAPH_GOLD_LO = np.array((242, 195, 0), dtype=np.uint8)
_TELEGRAPH_GOLD_HI = np.array((255, 237, 84), dtype=np.uint8)


def detect_attack_telegraph(image):
    """
    Lightweight (<2 ms) OpenCV/NumPy detector for high-luminance red / gold enemy attack warning
    flashes inside the central combat arena (excluding HUD edges, bars, timer, and skill cluster).

    Args:
        image (np.ndarray | None): 1280x720 RGB screenshot

    Returns:
        str: ``'none'``, ``'red'`` (limit-evade warning), or ``'gold'`` (parry / counter warning)
    """
    if image is None or not isinstance(image, np.ndarray) or image.ndim < 3:
        return 'none'
    x1, y1, x2, y2 = TELEGRAPH_ROI
    if image.shape[0] < y2 or image.shape[1] < x2:
        return 'none'
    roi = image[y1:y2, x1:x2]

    # Fast single-pass SIMD pre-filter; only refine channel differences inside the active bounding box
    red_area = 0
    red_mask = cv2.inRange(roi, _TELEGRAPH_RED_LO, _TELEGRAPH_RED_HI)
    if cv2.countNonZero(red_mask) >= TELEGRAPH_MIN_AREA:
        bx, by, bw, bh = cv2.boundingRect(red_mask)
        sub_roi = roi[by:by + bh, bx:bx + bw]
        sub_mask = red_mask[by:by + bh, bx:bx + bw]
        r, g, b = sub_roi[..., 0], sub_roi[..., 1], sub_roi[..., 2]
        refined = cv2.bitwise_and(
            sub_mask,
            cv2.bitwise_and(cv2.compare(cv2.subtract(r, g), 129, cv2.CMP_GT),
                            cv2.compare(cv2.subtract(r, b), 129, cv2.CMP_GT)),
        )
        red_area = _qualifying_flash_area(refined)

    gold_area = 0
    gold_mask = cv2.inRange(roi, _TELEGRAPH_GOLD_LO, _TELEGRAPH_GOLD_HI)
    if cv2.countNonZero(gold_mask) >= TELEGRAPH_MIN_AREA:
        bx, by, bw, bh = cv2.boundingRect(gold_mask)
        sub_roi = roi[by:by + bh, bx:bx + bw]
        sub_mask = gold_mask[by:by + bh, bx:bx + bw]
        r, g, b = sub_roi[..., 0], sub_roi[..., 1], sub_roi[..., 2]
        refined = cv2.bitwise_and(
            sub_mask,
            cv2.bitwise_and(cv2.compare(cv2.subtract(r, b), 169, cv2.CMP_GT),
                            cv2.compare(cv2.subtract(r, g), 8, cv2.CMP_GT)),
        )
        gold_area = _qualifying_flash_area(refined)

    if red_area and red_area >= gold_area:
        return 'red'
    if gold_area:
        return 'gold'
    if red_area:
        return 'red'
    return 'none'


def boss_break_ratio(image, boss_hp=None):
    """
    Measure the top boss break / stagger toughness bar fill ratio in ``[0.0, 1.0]``.

    Args:
        image (np.ndarray | None): 1280x720 RGB screenshot
        boss_hp (float | None): Pre-computed ``boss_hp_ratio(image)`` if already measured

    Returns:
        float | None: Toughness fill ratio, or ``None`` if no top boss HP bar is visible
    """
    if image is None or not isinstance(image, np.ndarray) or image.ndim < 3:
        return None
    x1, y1, x2, y2 = BOSS_BREAK_BAR
    if image.shape[0] <= y2 or image.shape[1] <= x2:
        return None
    if boss_hp is None:
        from tasks.combat.boss_catch import boss_hp_ratio
        boss_hp = boss_hp_ratio(image)
    if boss_hp is None:
        return None
    bar = image[y1:y2 + 1, x1:x2 + 1]
    r, g, b = bar[..., 0], bar[..., 1], bar[..., 2]
    # Active break/stagger recovery glow turns the track warm amber/gold
    gold_cols = ((r > 210) & (g > 155) & (b < 110)).sum(axis=0) >= 2
    if float(gold_cols.mean()) >= 0.2:
        return 0.0
    white_cols = ((r > 180) & (g > 180) & (b > 180)).sum(axis=0) >= 2
    return round(float(white_cols.mean()), 4)


def detect_boss_broken(image, boss_hp=None):
    """
    Returns:
        bool: True when a top boss HP bar is visible and its break/stagger gauge is depleted
    """
    ratio = boss_break_ratio(image, boss_hp=boss_hp)
    return ratio is not None and ratio <= BOSS_BROKEN_THRESHOLD


def count_elemental_marks(image):
    """
    Count glowing elemental mark orbs (元素印记) displayed directly above the player HP bar.
    """
    if image is None or not isinstance(image, np.ndarray) or image.ndim < 3:
        return 0
    x1, y1, x2, y2 = ELEMENT_MARK_AREA
    if image.shape[0] < y2 or image.shape[1] < x2:
        return 0
    crop = image[y1:y2, x1:x2]
    hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)
    vivid = ((hsv[..., 1] >= 120) & (hsv[..., 2] >= 165)).astype(np.uint8) * 255
    n, _, stats, _ = cv2.connectedComponentsWithStats(vivid)
    marks = 0
    for i in range(1, n):
        w = int(stats[i, cv2.CC_STAT_WIDTH])
        h = int(stats[i, cv2.CC_STAT_HEIGHT])
        area = int(stats[i, cv2.CC_STAT_AREA])
        if area < 65 or not (10 <= h <= 36) or w < 10 or w > 200:
            continue
        if w <= 34:
            if area <= 900 and 0.45 <= w / float(h) <= 2.2:
                marks += 1
        else:
            est = max(2, round(w / 22.0))
            if area >= est * 65:
                marks += est
    return marks


def detect_elemental_mark(image):
    """
    Returns:
        bool: True when elemental marks above the HP bar are primed for a burst window
    """
    return count_elemental_marks(image) >= ELEMENT_MARK_PRIMED_COUNT

def parse_clock(text):
    """
    Args:
        text (str): '剩余 02:40'

    Returns:
        int | None: Seconds left
    """
    res = re.search(r'(\d{1,2})[:：.](\d{2})', text.replace(' ', ''))
    if not res:
        return None
    minute, second = int(res.group(1)), int(res.group(2))
    if minute > 15 or second > 59:
        return None
    return minute * 60 + second


def parse_wave(text):
    """
    Args:
        text (str): '击败敌人波次1/2'

    Returns:
        tuple[int, int] | None:
    """
    res = re.search(r'(\d)\s*/\s*(\d)', text)
    if not res:
        return None
    return int(res.group(1)), int(res.group(2))


class FrameGrabber:
    """
    The screenshots of the fight by hand, taken in a thread: the next one is taken while the last one is looked at and
    answered, a look costs the longer of the two instead of their sum (adb screencap ~0.2 s on this device).

        grabber = FrameGrabber(device.screenshot_method)
        grabber.start()
        device.screenshot_method = grabber.next     # device.screenshot() gets the newest frame not handed out yet
        ...
        grabber.stop()
    """

    def __init__(self, capture, interval=0.):
        """
        Args:
            capture (callable): The real capture, returns an RGB image
            interval (float): Minimum seconds between captures, 0 for back-to-back
        """
        self.capture = capture
        self.interval = float(interval)
        self.lock = threading.Condition()
        self.frame = None
        self.seq = 0
        self.taken = 0
        self.error = None
        self.running = False
        self.thread = None

    def start(self):
        self.running = True
        self.thread = threading.Thread(target=self._run, name='FrameGrabber', daemon=True)
        self.thread.start()

    def _run(self):
        while self.running:
            started = time.monotonic() if self.interval > 0 else 0.
            try:
                image = self.capture()
            except Exception as e:
                with self.lock:
                    self.error = e
                    self.lock.notify_all()
                return
            with self.lock:
                self.frame = image
                self.seq += 1
                self.lock.notify_all()
            if self.interval > 0:
                rest = self.interval - (time.monotonic() - started)
                if rest > 0:
                    time.sleep(rest)

    def next(self, timeout=5.):
        """
        Returns:
            np.ndarray: The newest frame not handed out yet, waiting for it

        Raises:
            The error of the capture, TimeoutError if none comes
        """
        end = time.time() + timeout
        with self.lock:
            while self.seq == self.taken and self.error is None:
                left = end - time.time()
                if left <= 0:
                    raise TimeoutError('No frame from the grabber')
                self.lock.wait(left)
            if self.error is not None:
                raise self.error
            self.taken = self.seq
            return self.frame

    def stop(self):
        self.running = False
        if self.thread is not None:
            self.thread.join(timeout=2.)
            self.thread = None


@dataclass
class Pending:
    """An action sent, waiting for the game to show that it took it"""
    name: str
    issued: float
    tries: int = 1
    # The slot a switch goes to, the skill reading before a skill tap
    slot: int = None
    reading: float = 0.


@dataclass
class Member:
    """A member of the team identified during the fight, and what its kit has done in it"""
    slot: int
    hero: int
    profile: CharacterProfile
    # Lit share of its ready skill icon, the highest seen on two looks that agree
    level: float = 0.
    last_lit: float = 0.
    # Charges of its skill by the data, and the end of the charge recharging, None if all are there. Charges come back
    # one after the other: 末音 on 塑流 VI (12-04) cast twice 4 s apart, one charge back 15 s after the first cast,
    # the other one 15 s later
    used: int = 0
    recharge: float = None
    tapped: float = -math.inf
    # Times it came on the field and left it, its last entry skill
    entered: float = -math.inf
    left: float = -math.inf
    # Last time it went off the field in combat, shifted across out-of-combat gaps so bench ult charge pauses
    bench_at: float = -math.inf
    entry: float = -math.inf
    # Its skill taken on this visit (a support leaves after it)
    cast_here: float = None
    # The skill button on this look (control_skill_reading), None if not read; taps in a row the game did not take
    reading: float = None
    misses: int = 0
    # End of the state its ultimate gave (profile.ultimate_state)
    state_until: float = 0.
    # Its ultimate ring on its last look on the field (0 to 1)
    fill: float = 0.
    # Its own order of inputs (tasks/combat/rotations), None: the order of control_step()
    rotation: MemberRotation = None

    def bench_full(self, now):
        """
        Returns:
            float: Seconds its ultimate has been full off the field by BENCH_CHARGE, negative before
        """
        return now - self.bench_at - (1. - self.fill) / BENCH_CHARGE

    @property
    def name(self):
        return self.profile.name

    # The damage dealer of a team that has none by its kits, see _control_learn()
    dealer: bool = False

    @property
    def is_support(self):
        return self.profile.is_support and not self.dealer

    def charges(self, now):
        """
        Returns:
            int: Charges of its skill by the data
        """
        while self.recharge is not None and now >= self.recharge:
            self.used -= 1
            self.recharge = self.recharge + self.profile.skill_cd if self.used > 0 else None
        return self.profile.skill_charges - self.used

    def cast(self, now):
        """
        Its skill was taken at `now`
        """
        self.charges(now)
        if self.used <= 0:
            self.recharge = now + self.profile.skill_cd
        self.used = min(self.used + 1, self.profile.skill_charges)

    def ready_in(self, now):
        """
        Returns:
            float: Seconds until its skill has a charge by the data, 0 if it has one
        """
        if self.charges(now) > 0:
            return 0.
        return self.recharge - now


@dataclass
class ControlRecord:
    """What a fight by hand saw and did, for the record and its summary"""
    start: float = 0.
    looks: int = 0
    gaps: list = field(default_factory=list)
    actions: dict = field(default_factory=dict)
    acks: dict = field(default_factory=dict)
    fails: dict = field(default_factory=dict)
    clock_first: int = None
    clock_last: int = None

    def count(self, table, name):
        table[name] = table.get(name, 0) + 1


class CombatController:
    """
    Mixin of Combat (FieldCombat): the fight by hand at the speed of the screen.
    """
    control_attack = CONTROL_ATTACK
    # Attack held through an ultimate state that empowers held attacks and after a skill that derives a heavy attack
    # from a hold (涂山小玉). Measured on 塑流 VI 12-04: the boss wave took 96 / 105 s with the holds against 86 / 89 s
    # with taps (her three-stage empowered chain by taps beats the continuous held heavies), so taps
    control_state_hold = False
    # False: no kits, the generic rotation for every team (a switch every 25 s, the skill on a timer), for paired
    # measurements of the kits
    control_kits = True
    # True to read CombatClock / CombatWave / CombatDamage into ControlRecord during control_step() (off by default:
    # 3 OCR reads/s stall the controller loop on open-world and timed fights alike)
    control_record_ocr = False
    # The rotations of single characters (tasks/combat/rotations), False: every member by the order of control_step()
    control_member_rotations = True
    # Optional declarative YAML/JSON rotation profile (None keeps the default kit/generic controller 100% unchanged)
    control_rotation = None
    # True to dodge an enemy's attack at its wind-up ring / cross (technique.wind_up, a 完美闪避 when sent at once,
    # live 12-17) and to tap 星结合击 when the kibo's joint button shows (the stance gauge at a joint point). Off by
    # default, a task whose fights are timed turns them on (日渡尘影)
    control_wind_up = False
    control_joint = False
    _control_wind_up_at = 0.
    _control_rotation_runner = None
    _control_pending = None
    _control_rest = None
    _control_held = False
    _control_last = 0.
    _control_reads = None
    _control_record = None
    _control_record_ocr = False
    _control_file = None
    _control_writer = None
    _control_clock = None
    _control_wave = None
    _control_damage = None

    _control_grabber = None
    _control_capture = None
    _control_ended_at = None
    _control_throttle_next = 0.
    # Combat 2.0: telegraph cooldowns and boss HP-lock tracking
    _control_evade_until = 0.
    _control_last_evade_at = 0.
    _control_counter_until = 0.
    _control_is_boss = False
    _control_prev_hp = None
    _control_prev_slot = None
    _control_boss_hp = None
    _control_boss_hp_flat_since = None
    _control_boss_hp_flat_hits = 0
    _control_hp_locked = False
    _control_last_action = ''
    # The enemy locked on to in this fight
    _manual_locked = False
    # Element ids of the enemies of the fight to come, the boss first: the enemy_elements of the stage keywords, set
    # by the task once it selected its stage; () if not known (field fights)
    combat_enemies = ()

    @property
    def hp_locked(self):
        """bool: True when boss HP stayed strictly flat under hits for >= HP_LOCK_SECONDS."""
        return bool(self._control_hp_locked)

    def set_rotation(self, rotation):
        """
        Attach or clear a declarative YAML/JSON rotation profile for ``control_step()``.

        Args:
            rotation (RotationProfile | str | os.PathLike | None): Built-in profile name,
                ``RotationProfile``, YAML/JSON text or file path, or ``None`` to disable
        """
        if rotation is None:
            self.control_rotation = None
            self._control_rotation_runner = None
            return None
        if isinstance(rotation, RotationProfile):
            profile = rotation
        elif (isinstance(rotation, str) and '\n' not in rotation and '\r' not in rotation
              and not os.path.isfile(rotation)):
            try:
                profile = get_builtin_rotation(rotation)
            except Exception:
                profile = load_rotation_yaml(rotation)
        else:
            profile = load_rotation_yaml(rotation)
        self.control_rotation = profile
        self._control_rotation_runner = RotationRunner(profile)
        return profile

    def control_detect_telegraph(self):
        """Detect red/gold enemy attack telegraph flashes on the current screenshot."""
        return detect_attack_telegraph(self.device.image)

    def control_boss_hp(self):
        """Read active top boss HP layer ratio in [0.0, 1.0], or None if no top boss HP bar is shown."""
        from tasks.combat.boss_catch import boss_active_layer_ratio
        return boss_active_layer_ratio(self.device.image)

    def control_boss_broken(self, boss_hp=None):
        """Return True if the top boss's break/stagger gauge is depleted."""
        return detect_boss_broken(self.device.image, boss_hp=boss_hp)

    def control_elemental_mark(self):
        """Return True if elemental marks above the player HP bar are primed."""
        return detect_elemental_mark(self.device.image)

    def _control_update_hp_lock(self, boss_hp, hit_active, now, adds_present=False):
        """
        Track boss HP deltas across looks: if hits are landing while boss HP stays strictly flat
        for >= HP_LOCK_SECONDS, enter HP-lock and hold back Ultimate and burst skills until HP drops.
        When summoned adds/totems are on screen alongside the boss (`adds_present`), release HP-lock
        immediately so AoE skills/ultimates/Kibo skills clear the adds shielding the boss.
        """
        if boss_hp is None or boss_hp <= 0.0 or getattr(self, '_control_disable_hp_lock', False):
            self._control_boss_hp = None
            self._control_boss_hp_flat_since = None
            self._control_boss_hp_flat_hits = 0
            self._control_hp_locked = False
            return False
        if adds_present:
            self._control_boss_hp = boss_hp
            self._control_boss_hp_flat_since = None
            self._control_boss_hp_flat_hits = 0
            self._control_hp_locked = False
            return False

        if self._control_boss_hp is None:
            self._control_boss_hp = boss_hp
            self._control_boss_hp_flat_since = now if hit_active else None
            self._control_boss_hp_flat_hits = 1 if hit_active else 0
            self._control_hp_locked = False
            return False

        if boss_hp < self._control_boss_hp - HP_LOCK_EPSILON:
            if self._control_hp_locked:
                logger.info(f'Boss HP resumed dropping ({self._control_boss_hp:.3f} -> {boss_hp:.3f}): '
                            f'releasing HP-lock')
                # Slow-dropping Phase-2 high-DR boss shields must not immediately re-lock 2.5s later
                self._control_hp_lock_cooldown = now + HP_LOCK_REENTRY_COOLDOWN
            self._control_boss_hp = boss_hp
            self._control_boss_hp_flat_since = now if hit_active else None
            self._control_boss_hp_flat_hits = 1 if hit_active else 0
            self._control_hp_locked = False
            return False

        if now < getattr(self, '_control_hp_lock_cooldown', 0.0):
            self._control_boss_hp = boss_hp
            self._control_boss_hp_flat_since = None
            self._control_boss_hp_flat_hits = 0
            self._control_hp_locked = False
            return False

        if boss_hp > self._control_boss_hp + 0.05:
            # New phase / fresh boss bar
            self._control_boss_hp = boss_hp
            self._control_boss_hp_flat_since = now if hit_active else None
            self._control_boss_hp_flat_hits = 1 if hit_active else 0
            self._control_hp_locked = False
            return False

        # Strictly flat boss HP
        if hit_active:
            if self._control_boss_hp_flat_since is None:
                self._control_boss_hp_flat_since = now
            self._control_boss_hp_flat_hits += 1
            flat_dt = now - self._control_boss_hp_flat_since
            if flat_dt >= HP_LOCK_MAX_SECONDS and self._control_hp_locked:
                logger.info(
                    f'Boss HP flat at {boss_hp:.3f} reached {HP_LOCK_MAX_SECONDS}s cap: '
                    f'releasing HP-lock to re-lock & probe gap-close skills'
                )
                self._control_hp_locked = False
                self._control_hp_lock_cooldown = now + HP_LOCK_REENTRY_COOLDOWN
                self._control_boss_hp_flat_since = None
                self._control_boss_hp_flat_hits = 0
                self._manual_locked = False
                return False
            if flat_dt >= HP_LOCK_SECONDS and self._control_boss_hp_flat_hits >= HP_LOCK_MIN_HITS:
                if not self._control_hp_locked:
                    logger.info(f'Boss HP flat at {boss_hp:.3f} for >= {HP_LOCK_SECONDS}s under hits: '
                                f'HP-locked, holding burst')
                self._control_hp_locked = True
        return self._control_hp_locked

    def _control_main_slot(self, now):
        """Return the main DPS slot if the team is resolved and a dealer can field, else None."""
        if not self._control_resolved or not self._control_members:
            return None
        slot = self._control_slot
        sides = list(self._control_sides)
        side_hp = dict(zip(sides, self.team_side_hp()))
        dealers = [s for s, m in sorted(self._control_members.items()) if not m.is_support]
        able = [s for s in dealers if s == slot or (s in sides and self._control_can_come(s, side_hp, now))]
        return self.control_main(able) if able else None

    def _control_resolve_swap_target(self, target, hp, now):
        """Resolve a declarative rotation swap target ('main' | 'support' | 'next' | 1 | 2 | 3) to a side slot."""
        sides = [s for s in self._control_sides if s is not None]
        if not sides:
            return None
        side_hp = dict(zip(self._control_sides, self.team_side_hp()))
        available = [s for s in sides if self._control_can_come(s, side_hp, now)]
        if not available:
            return None
        if isinstance(target, int):
            return target if target in available else None
        if target == 'main':
            main = self._control_main_slot(now)
            return main if main in available else None
        if target == 'support':
            if self._control_members:
                for s in available:
                    member = self._control_members.get(s)
                    if member is not None and member.is_support:
                        return s
            return max(available, key=lambda s: -1. if side_hp.get(s) is None else side_hp[s])
        # 'next': pick the next available side slot
        return available[0]

    def _control_exec_rotation(self, step, member, reading, hp, ultimate, kibo, skill, suppress_burst, hp_locked, now):
        """Execute one ``RotationStep`` chosen by ``RotationRunner``."""
        from tasks.combat.field import FIGHT_ATTACK, FIGHT_COUNTER, FIGHT_EVADE, FIGHT_KIBO, FIGHT_SKILL, FIGHT_ULTIMATE
        if step is None:
            self.control_release()
            self.control_tap(FIGHT_ATTACK)
            return 'attack'
        kind = step.action
        if kind == 'evade':
            self.control_release()
            self.control_tap(FIGHT_EVADE)
            self._control_evade_until = now + TELEGRAPH_EVADE_COOLDOWN
            return 'evade'
        if kind == 'counter':
            self.control_release()
            self.control_tap(FIGHT_COUNTER)
            self._control_counter_until = now + TELEGRAPH_COUNTER_COOLDOWN
            return 'counter'
        if kind == 'ultimate' and not suppress_burst and self._control_wants('ultimate', ultimate, now):
            self.control_release()
            self.control_tap(FIGHT_ULTIMATE)
            self._control_sent('ultimate', now)
            return 'ultimate'
        if kind == 'kibo_skill' and not suppress_burst and self._control_wants('kibo', kibo, now):
            self.control_release()
            self.control_tap(FIGHT_KIBO)
            self._control_sent('kibo', now)
            return 'kibo'
        if kind == 'skill' and (not hp_locked or (member is not None and member.is_support)):
            self.control_release()
            if member is not None:
                self.control_skill_tap(member, reading, now)
            else:
                self.control_tap(FIGHT_SKILL)
            self._field_skill.reset()
            return 'skill'
        if kind == 'swap':
            target_slot = self._control_resolve_swap_target(step.target, hp, now)
            if target_slot is not None and self.control_switch_to(target_slot, now):
                return 'switch'
            if step.target in ('next', 'support') and self.field_switch(hp):
                self.control_release()
                if not (hasattr(self, 'is_field_locked_on') and self.is_field_locked_on()):
                    self._manual_locked = False
                self._control_transit = now + SWITCH_ACK
                return 'switch'
        if kind in ('hold_attack', 'heavy'):
            self.control_hold()
            return 'hold'
        if kind == 'wait':
            self.control_release()
            return 'wait'
        self.control_release()
        self.control_tap(FIGHT_ATTACK)
        return 'attack'

    def combat_enemy_elements(self):
        """
        Returns:
            tuple[int, ...]: Element ids of the enemies of this fight, the boss first; () if not known. The fight by
                hand keeps the damage dealer with the best element against them on the field
        """
        return self.combat_enemies

    def control_reset(self, keep_team=False, record_ocr=None):
        """
        A fight by hand starts: the screenshots come from a thread from now on

        Args:
            keep_team (bool): Keep the team learned in an earlier fight of this task (field fights: the team does not
                change between them, a short fight would spend its first seconds visiting each slot again). The
                members keep their skill cooldowns and ultimates, the slot on the field is read again
            record_ocr (bool | None): Read CombatClock / CombatWave / CombatDamage HUD OCR during control_step();
                None uses `self.control_record_ocr` (False by default)
        """
        now = time.time()
        self.field_timers_reset()
        self._control_pending = {}
        self._control_rest = {}
        self._control_record_ocr = bool(self.control_record_ocr if record_ocr is None else record_ocr)
        if not keep_team or self._control_team is None:
            self._control_team = TeamLearner()
            self._control_size = 1
            self._control_members = {}
            self._control_resolved = False
        else:
            gap = max(0., now - self._control_ended_at) if self._control_ended_at is not None else 0.
            for member in self._control_members.values():
                if member.bench_at > -math.inf:
                    member.bench_at += gap
                member.misses = 0
        self._control_seen = {}
        self._control_generic = not self.control_kits
        self._control_ended_at = None
        self._manual_locked = False
        self._control_slot = None
        self._control_slot_read = None
        self._control_arrived = now
        self._control_who_next = 0.
        self._control_followup = 0.
        self._control_followup_hold = False
        self._control_ultimate = None
        self._control_main_logged = None
        self._control_stay = 0.
        self._control_refused = {}
        self._control_refuse_streak = {}
        self._control_sides = [None, None]
        self._control_transit = 0.
        self._control_held = False
        self._control_last = 0.
        self._control_throttle_next = 0.
        self._control_evade_until = 0.
        self._control_last_evade_at = 0.
        self._control_counter_until = 0.
        self._control_is_boss = False
        self._control_prev_hp = None
        self._control_prev_slot = None
        self._control_boss_hp = None
        self._control_boss_hp_flat_since = None
        self._control_boss_hp_flat_hits = 0
        self._control_hp_locked = False
        self._control_hp_lock_cooldown = 0.0
        self._control_last_action = ''
        if self.control_rotation is not None:
            if self._control_rotation_runner is None or self._control_rotation_runner.profile != self.control_rotation:
                self.set_rotation(self.control_rotation)
            else:
                self._control_rotation_runner.reset()
        else:
            self._control_rotation_runner = None
        self.control_reset_reads()
        self._control_grab()
        self._control_open_log()
        logger.info(f'Fight by hand: frames from a thread, attack by {self.control_attack}')

    def _control_grab(self):
        """
        The screenshots of the fight from a FrameGrabber, no wait between two of them (paced on CloudWeb)
        """
        if self._control_grabber is not None:
            return
        capture = self.device.screenshot_method
        interval = CONTROL_INTERVAL if getattr(self.device, 'is_cloud_web', False) else 0.
        grabber = FrameGrabber(capture, interval=interval)
        grabber.start()
        self._control_capture = capture
        self._control_grabber = grabber
        self.device.screenshot_method = grabber.next
        self.device.screenshot_interval_set(0)

    def _control_ungrab(self):
        grabber = self._control_grabber
        if grabber is None:
            return
        grabber.stop()
        self.device.screenshot_method = self._control_capture
        self._control_grabber = None
        self._control_capture = None

    def control_reset_reads(self):
        self._control_reads = {'timer': Timer(READ_TIMER), 'wave': Timer(READ_WAVE), 'damage': Timer(READ_DAMAGE)}
        self._control_record = ControlRecord(start=time.time())
        self._control_clock = None
        self._control_wave = None
        self._control_damage = None

    """
    Record
    """

    def _control_open_log(self):
        self._control_close_log()
        try:
            os.makedirs(CONTROL_LOG, exist_ok=True)
            path = os.path.join(CONTROL_LOG, f'{datetime.now():%Y%m%d_%H%M%S}_{self.control_attack}.csv')
            self._control_file = open(path, 'w', newline='', encoding='utf-8')
            self._control_writer = csv.writer(self._control_file)
            self._control_writer.writerow(['t', 'gap', 'clock', 'wave', 'damage', 'bars', 'top', 'hp', 'combo',
                                           'ult', 'kibo', 'action', 'slot', 'hero', 'skill', 'plan', 'ult_fill',
                                           'kibo_fill'])
        except OSError as e:
            logger.warning(f'No record of the fight: {e}')
            self._control_file = self._control_writer = None

    def _control_close_log(self):
        if self._control_file is not None:
            try:
                self._control_file.close()
            except OSError:
                pass
        self._control_file = self._control_writer = None

    def _control_write(self, row):
        if self._control_writer is not None:
            try:
                self._control_writer.writerow(row)
            except (OSError, ValueError):
                self._control_close_log()

    def control_summary(self):
        """
        Returns:
            dict: Looks, their gaps (p50 / p95), actions sent and taken, the game clock seen first and last
        """
        record = self._control_record
        if record is None:
            return {}
        gaps = sorted(record.gaps)

        def pick(q):
            return round(gaps[min(int(q * len(gaps)), len(gaps) - 1)], 3) if gaps else None

        return {
            'looks': record.looks, 'gap_p50': pick(0.5), 'gap_p95': pick(0.95),
            'seconds': round(time.time() - record.start, 1), 'actions': dict(record.actions),
            'acks': dict(record.acks), 'fails': dict(record.fails),
            'clock_first': record.clock_first, 'clock_last': record.clock_last,
            'team': {slot: member.name for slot, member in sorted((self._control_members or {}).items())},
            'generic': self._control_generic,
            'hp_locked': self._control_hp_locked,
            'rotation': self.control_rotation.name if isinstance(self.control_rotation, RotationProfile) else None,
            'member_rotations': [m.rotation.profile.name for _, m in sorted((self._control_members or {}).items())
                                 if m.rotation is not None],
        }

    """
    HUD readers
    """

    def control_clock(self):
        """
        Returns:
            int | None: Seconds left on the game clock of the stage (剩余 02:40), read once a second
        """
        if self._control_reads['timer'].reached():
            self._control_reads['timer'].reset()
            seconds = parse_clock(Ocr(OCR_TIMER, name='CombatClock').ocr_single_line(self.device.image))
            if seconds is not None:
                self._control_clock = seconds
                record = self._control_record
                if record.clock_first is None:
                    record.clock_first = seconds
                record.clock_last = seconds
        return self._control_clock

    def control_wave(self):
        if self._control_reads['wave'].reached():
            self._control_reads['wave'].reset()
            wave = parse_wave(Ocr(OCR_WAVE, name='CombatWave').ocr_single_line(self.device.image))
            if wave is not None:
                self._control_wave = wave
        return self._control_wave

    def control_damage(self):
        """
        Returns:
            int | None: DAMAGE under COMBO, the damage of the current chain of hits (it restarts with the chain)
        """
        if self._control_reads['damage'].reached():
            self._control_reads['damage'].reset()
            if self.is_combo():
                self._control_damage = Digit(OCR_DAMAGE, name='CombatDamage').ocr_single_line(self.device.image)
            else:
                self._control_damage = None
        return self._control_damage

    def control_ultimate_fill(self):
        """
        Returns:
            float: How full the ultimate ring of the member on the field is, 0 to 1 (its energy)
        """
        from tasks.combat.field import ring_fill
        center, radius = ULTIMATE_RING
        return ring_fill(self.device.image, center, radius)

    def is_ultimate_ready(self):
        return self.control_ultimate_fill() > 0.9

    def control_kibo_fill(self):
        """
        Returns:
            float: How full the kibo skill ring of the member on the field is, 0 to 1 (each member brings its own kibo)
        """
        from tasks.combat.field import KIBO_RING_CENTER, KIBO_RING_RADIUS, ring_fill
        return ring_fill(self.device.image, KIBO_RING_CENTER, KIBO_RING_RADIUS)

    def is_kibo_ready(self):
        return self.control_kibo_fill() > 0.9

    """
    Inputs
    """

    def control_tap(self, button):
        """
        One short tap in the middle of a button, the finger of taps: 40 ms down, no wait after it

        Args:
            button (ClickButton | tuple[int, int]): A button, or a point
        """
        if isinstance(button, tuple):
            x, y = button
        else:
            x1, y1, x2, y2 = button.button
            x, y = (x1 + x2) // 2, (y1 + y2) // 2
        builder = TouchBuilder(self.device, contact=0)
        builder.down(x, y).commit().wait(TAP_DOWN_MS)
        builder.up().commit()
        builder.send()

    def control_hold(self):
        """
        Keep a finger on the attack button
        """
        if self._control_held:
            return
        from tasks.combat.field import FIGHT_ATTACK
        x, y = FIGHT_ATTACK
        builder = TouchBuilder(self.device, contact=CONTACT_ATTACK)
        builder.down(x, y).commit()
        builder.send()
        self._control_held = True

    def control_release(self):
        """
        Lift a held attack. Called on every way out of the fight by hand
        """
        if not self._control_held:
            return
        builder = TouchBuilder(self.device, contact=CONTACT_ATTACK)
        builder.up().commit()
        builder.send()
        self._control_held = False

    def control_end(self):
        """
        The fight by hand is over: the finger lifted, the screenshots taken as before, the record closed and summed up
        """
        now = time.time()
        self._control_ended_at = now
        if self._control_slot is not None and self._control_members and self._control_slot in self._control_members:
            member = self._control_members[self._control_slot]
            member.left = now
            member.bench_at = now
        try:
            self.control_release()
        finally:
            self._control_ungrab()
            self._control_close_log()
            if self._control_record is not None:
                logger.attr('FightByHand', self.control_summary())

    """
    Acknowledgment
    """

    def _control_track(self, name, ready, now):
        """
        An action sent and not taken yet: taken when its ring drained on this look, dropped after its second try

        Args:
            name (str): 'ultimate' or 'kibo'
            ready (bool): Its ring is full on this look
            now (float):

        Returns:
            bool: If the game took it on this look
        """
        pending = self._control_pending.get(name)
        if pending is None:
            return False
        record = self._control_record
        if not ready:
            record.count(record.acks, name)
            del self._control_pending[name]
            return True
        if pending.tries >= 2 and now - pending.issued >= ACK_TIMEOUT:
            logger.warning(f'{name} not taken twice, rest {ACK_REST}s')
            record.count(record.fails, name)
            del self._control_pending[name]
            self._control_rest[name] = now + ACK_REST
        return False

    def _control_wants(self, name, ready, now):
        """
        Returns:
            bool: If `name` may be sent on this look: its ring full, not waiting for the game to take the last one,
                not resting after two tries
        """
        if not ready:
            return False
        pending = self._control_pending.get(name)
        if pending is not None:
            return now - pending.issued >= ACK_TIMEOUT
        return now >= self._control_rest.get(name, 0.)

    def _control_sent(self, name, now, **kwargs):
        pending = self._control_pending.get(name)
        if pending is None:
            self._control_pending[name] = Pending(name=name, issued=now, **kwargs)
        else:
            pending.tries += 1
            pending.issued = now

    """
    Who is on the field (tasks/combat/identity.py) and its kit (tasks/combat/profile.py)
    """

    _control_team = None
    _control_size = 1
    _control_members = None
    _control_slot = None
    _control_slot_read = None
    _control_arrived = 0.
    _control_seen = None
    _control_who_next = 0.
    _control_followup = 0.
    # The follow-up is a held attack instead of taps
    _control_followup_hold = False
    # (slot, time) of the last ultimate taken, its member may be identified a moment later
    _control_ultimate = None
    _control_stay = 0.
    _control_refused = None
    _control_refuse_streak = None
    _control_generic = False
    _control_resolved = False
    _control_sides = (None, None)
    # A switch tapped and not seen yet: the member on the field is not known until then
    _control_transit = 0.

    def control_who(self, now):
        """
        The slot on the field, from the slot badges of the side portraits on every look: a change on two looks that
        agree is a switch taken. The skill icon votes for the member of the slot on every look until it is known, then
        once a second (TeamLearner).

        Returns:
            Member | None: The member on the field, None while its slot or its member is not known
        """
        sides = self.team_side_slots()
        self._control_sides = sides
        shown = [s for s in sides if s is not None]
        self._control_size = max(self._control_size, 1 + len(set(shown)))
        slot = self.team_active_slot(sides)
        if slot is not None and slot != self._control_slot:
            if slot == self._control_slot_read:
                self._control_arrive(slot, now)
            self._control_slot_read = slot
        else:
            self._control_slot_read = slot
        slot = self._control_slot
        if slot is None or now < self._control_transit:
            return None
        if now >= self._control_who_next or slot not in self._control_members:
            self._control_who_next = now + IDENTIFY_INTERVAL
            team = self._control_team.team()
            candidates = list(team.values()) if len(team) >= self._control_size else None
            hero, _ = skill_icons().identify(self.device.image, candidates)
            self._control_team.add(slot, hero)
            self._control_learn()
        return self._control_members.get(slot)

    def _control_arrive(self, slot, now):
        """
        The member of `slot` came on the field: the switch was taken, entry and exit skills fired if ready
        """
        last = self._control_slot
        if last is not None:
            self._control_seen[last] = self._control_seen.get(last, 0.) + now - self._control_arrived
            if last in self._control_members:
                self._control_members[last].left = now
                self._control_members[last].bench_at = now
        self._control_slot = slot
        self._control_arrived = now
        self._control_who_next = now
        self._control_transit = 0.
        if not (hasattr(self, 'is_field_locked_on') and self.is_field_locked_on()):
            self._manual_locked = False
        pending = self._control_pending.pop('switch', None)
        if pending is not None:
            self._control_record.count(self._control_record.acks, 'switch')
        member = self._control_members.get(slot)
        if member is None:
            return
        member.entered = now
        member.cast_here = None
        profile = member.profile
        entry = profile.swap == 'entry' and now - member.entry >= profile.swap_cd
        if member.rotation is not None:
            member.rotation.arrive(entry)
        if entry:
            member.entry = now
            if profile.swap_followup:
                # Attacks right after the entry derive its follow-up
                self._control_followup = now + FOLLOWUP_WINDOW
                self._control_followup_hold = False

    def _control_learn(self):
        """
        Members of the slots known by the votes of TeamLearner, with their kits. Logs the team once it is known.
        """
        for slot, hero in self._control_team.team().items():
            member = self._control_members.get(slot)
            if member is not None and member.hero == hero:
                continue
            profile = character_profile(hero)
            if profile.supported != 'kit':
                continue
            rotation = member_rotation(hero) if self.control_member_rotations else None
            self._control_members[slot] = Member(slot=slot, hero=hero, profile=profile,
                                                 rotation=MemberRotation(rotation) if rotation else None)
            if rotation:
                logger.info(f'Rotation of slot {slot}: {rotation.name}')
            if slot == self._control_slot:
                self._control_members[slot].entered = self._control_arrived
        if not self._control_resolved and len(self._control_members) >= self._control_size:
            self._control_resolved = True
            if all(m.profile.is_support for m in self._control_members.values()):
                # Nobody would keep the field: the one with the strongest normal chain does
                max(self._control_members.values(), key=lambda m: (m.profile.chain, -m.slot)).dealer = True
            team = ', '.join(f'{slot} {m.name}{" (support)" if m.is_support else ""}'
                             for slot, m in sorted(self._control_members.items()))
            logger.info(f'Team: {team}')

    """
    The skill of the member on the field
    """

    def _control_state(self, member):
        """
        The state the last ultimate gave the member on the field (profile.ultimate_state): until when it lasts, kept
        on the field for it unless a switch keeps it. The ultimate may be taken before its member is identified.
        """
        ultimate = self._control_ultimate
        if member is None or ultimate is None or not member.profile.ultimate_state:
            return
        slot, taken = ultimate
        if slot != member.slot or member.state_until >= taken:
            return
        member.state_until = taken + member.profile.state_seconds
        if not member.profile.state_inherited:
            self._control_stay = max(self._control_stay, member.state_until)

    def control_skill_reading(self, member):
        """
        Returns:
            float | None: Lit share of its skill icon against its ready share, 1 ready, ~0.1 just cast. None when the
                icon is covered (an effect, an animation) or matches another member of the team better (a switch
                going on)
        """
        heroes = {m.hero for m in self._control_members.values()} | {member.hero}
        matches = skill_icons().match(self.device.image, heroes)
        score, lit = matches[member.hero]
        if score < SKILL_READ_SCORE or any(other > score for hero, (other, _) in matches.items()
                                           if hero != member.hero):
            member.last_lit = 0.
            return None
        # The ready share is the highest seen on two looks that agree, a flash of an effect over the button is one look
        member.level = max(member.level, min(lit, member.last_lit))
        member.last_lit = lit
        return lit / max(member.level, SKILL_LEVEL_FLOOR)

    def control_skill_due(self, member, reading, now):
        """
        The skill of the member on the field, by the button and by the data: a tap taken when the reading drops, a tap
        not taken is tried again.

        Returns:
            bool: If the skill is to be tapped on this look
        """
        record = self._control_record
        pending = self._control_pending.get('skill')
        if pending is not None and pending.slot != member.slot:
            # Tapped for the member who left
            del self._control_pending['skill']
            pending = None
        if pending is not None:
            if reading is not None and (reading <= pending.reading - SKILL_ACK_DROP or reading < SKILL_DIM):
                # The icon went dark or lost a charge: taken
                member.cast(pending.issued)
                member.cast_here = pending.issued
                member.misses = 0
                if member.rotation is not None:
                    member.rotation.took('skill', now)
                record.count(record.acks, 'skill')
                del self._control_pending['skill']
            elif now - pending.issued >= (ACK_TIMEOUT if reading is not None else SKILL_ACK_HIDDEN):
                record.count(record.fails, 'skill')
                del self._control_pending['skill']
                member.misses += 1
                if member.misses >= 2:
                    # Not taken twice: the reading is wrong for now, or the character cannot cast, rest
                    member.misses = 0
                    member.tapped = now + ACK_REST
            else:
                return False
        if now - member.tapped < SKILL_GAP:
            return False
        if reading is None:
            return member.charges(now) > 0
        if reading < SKILL_DIM:
            return False
        if reading >= SKILL_BRIGHT:
            return True
        return member.charges(now) > 0

    def control_skill_tap(self, member, reading, now):
        from tasks.combat.field import FIGHT_SKILL
        self.control_tap(FIGHT_SKILL)
        member.tapped = now
        self._control_pending['skill'] = Pending(name='skill', issued=now, slot=member.slot,
                                                 reading=1. if reading is None else reading)
        if member.profile.skill_followup:
            # Attacks during the skill derive its follow-up
            self._control_followup = now + FOLLOWUP_WINDOW
            self._control_followup_hold = False
        elif member.profile.skill_hold and self.control_state_hold:
            # Attack held after the skill derives a heavy attack
            self._control_followup = now + SKILL_HOLD_WINDOW
            self._control_followup_hold = True

    """
    Switches the kits ask for
    """

    def control_switch_to(self, slot, now):
        """
        Put the member of a slot on the field: a tap on the side portrait with its slot number, taken when the slot on
        the field changes (control_who)

        Returns:
            bool: If tapped
        """
        from tasks.combat.team import SIDE_PORTRAITS
        sides = list(self._control_sides)
        if slot not in sides:
            return False
        self.control_release()
        self.control_tap(SIDE_PORTRAITS[sides.index(slot)])
        self._control_sent('switch', now, slot=slot)
        self._control_transit = now + SWITCH_ACK
        self._field_switch.reset()
        return True

    def _control_switch_pending(self, now):
        """
        Returns:
            int | None: The slot of a switch to try again, None if no switch waits or it waits for the game
        """
        pending = self._control_pending.get('switch')
        if pending is None or now - pending.issued < SWITCH_ACK:
            return None
        if pending.slot not in self._control_sides:
            # Only clear refuse streak if `pending.slot` actually took the field (not on 1-frame `[None, None]` cut-in)
            if self._control_refuse_streak is not None and pending.slot == self._control_slot:
                self._control_refuse_streak.pop(pending.slot, None)
            del self._control_pending['switch']
            return None
        if pending.tries >= 2:
            streaks = self._control_refuse_streak if self._control_refuse_streak is not None else {}
            streak = streaks.get(pending.slot, 0) + 1
            streaks[pending.slot] = streak
            self._control_refuse_streak = streaks
            # A KO'd side portrait turns gray and reads `slot_hp is None`; 3 consecutive double-refusals (6 taps)
            # confirms KO -> rest 300s so living dealers stay on field instead of spamming a dead slot.
            side_map = dict(zip(self._control_sides, self.team_side_hp()))
            slot_hp = side_map.get(pending.slot)
            if slot_hp is not None and slot_hp >= 0.08:
                rest = min(REFUSED_REST * streak, 15.0)
            else:
                rest = REFUSED_REST if streak == 1 else (REFUSED_REST * 3.0 if streak == 2 else 300.0)
            logger.warning(f'Switch to slot {pending.slot} not taken twice (streak {streak}), it rests {rest:.1f}s')
            self._control_record.count(self._control_record.fails, 'switch')
            self._control_refused[pending.slot] = now + rest
            del self._control_pending['switch']
            return None
        return pending.slot

    def _control_can_come(self, slot, side_hp, now, min_hp=None):
        """
        Returns:
            bool: If the member of a slot may come on the field: shown at the side, not low, not refused a moment ago
        """
        hp = side_hp.get(slot)
        if hp is not None and hp >= 0.08:
            # Visible colored HP bar proves this teammate is alive: clear any 300s KO ban once short 15s cooldown passed
            if self._control_refuse_streak is not None:
                self._control_refuse_streak.pop(slot, None)
            if self._control_refused.get(slot, -math.inf) - now > 15.0:
                self._control_refused[slot] = now
        if now < self._control_refused.get(slot, -math.inf):
            return False
        if hp is None and slot in side_hp:
            if any(v is not None for v in side_hp.values()):
                return False
            if hasattr(self, 'is_hp_bar') and self.is_hp_bar():
                return False
        from tasks.combat.field import FIELD_SWITCH_HP
        floor = FIELD_SWITCH_HP if min_hp is None else min_hp
        return hp is None or hp >= floor

    def _control_low_hp_swap_slot(self, hp, now):
        """
        Choose a tracked (`control_switch_to`) defensive replacement when the on-field member is below `FIELD_SWITCH_HP`
        without causing `<45%` dealer <-> `>45%` support ping-pong:
        - Prefers a healthier off-field dealer (`>= FIELD_SWITCH_HP`, or `>= 0.28` when `hp < 0.25`).
        - Only evacuates into a support (`is_support`) on critical `< 0.24` HP when no healthier dealer can take over.
        """
        from tasks.combat.field import FIELD_SWITCH_HP

        if hp is None or hp >= FIELD_SWITCH_HP or self._control_generic:
            return None
        if 'switch' in self._control_pending or now < self._control_transit:
            return None
        min_stay = 1.4 if hp < 0.25 else 2.6
        if now - self._control_arrived < min_stay:
            return None
        sides = list(self._control_sides)
        if not any(s is not None for s in sides):
            return None
        side_map = dict(zip(sides, self.team_side_hp()))
        dealer_floor = 0.18 if hp < 0.25 else FIELD_SWITCH_HP
        dealer_cands = []
        support_cands = []
        for s in sides:
            if s is None or s == self._control_slot:
                continue
            if now < self._control_refused.get(s, -math.inf):
                continue
            sh = side_map.get(s)
            if sh is None or sh < hp + 0.10:
                continue
            m = self._control_members.get(s)
            if m is not None and m.is_support:
                if hp < 0.12 and sh >= 0.22:
                    support_cands.append(s)
            elif sh >= dealer_floor:
                dealer_cands.append(s)
        if dealer_cands:
            return max(dealer_cands, key=lambda s: side_map[s])
        if support_cands:
            return max(support_cands, key=lambda s: side_map[s])
        return None

    def control_plan(self, member, now, ultimate=False):
        """
        The switch of this look:
        - the team is learned by visiting each slot (SCOUT_STAY each)
        - a support comes in when the buff of its last visit ran out and its skill is ready, leaves after its skill
          (an exit skill gives the team its buff)
        - the main damage dealer (the first of the team in slot order) keeps the field; another one visits for its
          entry, its skill and their follow-ups while the main one cools down
        - a member whose ultimate has been full off the field for BENCH_FULL comes in for it
        - no switch during a follow-up, right after an ultimate, before FIELD_STAY, or with the ultimate of the one on
          the field full (cast first)

        Args:
            member (Member | None): On the field
            now (float):
            ultimate (bool): The ultimate ring of the one on the field is full on this look

        Returns:
            int | None: The slot to put on the field, None to stay
        """
        if 'switch' in self._control_pending:
            return self._control_switch_pending(now)
        slot = self._control_slot
        if slot is None or self._control_generic or now < self._control_transit:
            return None
        here = now - self._control_arrived
        if here < FIELD_STAY or now < self._control_followup or now < self._control_stay:
            return None
        if ultimate and now >= self._control_rest.get('ultimate', 0.):
            # Its ultimate is cast before it leaves (not taken twice: it rests, and the member may leave)
            return None
        sides = list(self._control_sides)
        side_hp = dict(zip(sides, self.team_side_hp()))
        if not self._control_resolved:
            return self._control_scout(member, sides, side_hp, here, now)
        if member is None:
            return None
        members = self._control_members
        supports = [s for s, m in sorted(members.items()) if m.is_support]
        dealers = [s for s, m in sorted(members.items()) if not m.is_support]
        able = [s for s in dealers if s == slot or (s in sides and self._control_can_come(s, side_hp, now))]
        reclaim_able = [
            s
            for s in dealers
            if s == slot or (s in sides and self._control_can_come(s, side_hp, now, min_hp=0.20))
        ]
        main = self.control_main(reclaim_able) if reclaim_able else slot
        if member.is_support:
            cast = member.cast_here
            if (cast is not None and now - cast >= SUPPORT_STAY) or here >= SUPPORT_MAX:
                if main != slot:
                    return main
                # If all dealers are in [0.14, 0.20) HP, still rotate back to the healthiest living dealer
                # (above the <0.12 support emergency floor) instead of stranding the support on field indefinitely
                alive_dealers = [
                    s
                    for s in dealers
                    if s != slot
                    and s in sides
                    and now >= self._control_refused.get(s, -math.inf)
                    and side_hp.get(s) is not None
                    and side_hp[s] >= 0.14
                ]
                if alive_dealers:
                    return max(alive_dealers, key=lambda s: side_hp[s])
                return None
            return None
        for s in supports:
            support = members[s]
            buff = support.profile.team_buff
            if s in sides and now - support.left >= buff and support.ready_in(now) <= 0 \
                    and self._control_can_come(s, side_hp, now):
                return s
        if slot != main:
            # A visiting dealer: back to the main one when its skill has no charge left
            if self._control_skill_spent(member, now) or here >= VISIT_MAX:
                return main if main in sides else None
            return None
        if not self._control_skill_spent(member, now):
            return None
        # The main dealer cooling down: another dealer with its skill ready visits. A main one dark on the button that
        # the data thinks ready had a cast not seen
        if member.ready_in(now) >= VISIT_WAIT or member.charges(now) > 0:
            for s in able:
                if s != slot and members[s].ready_in(now) <= 0:
                    return s
        # A member whose ultimate is full off the field: the longest full first
        full = [(members[s].bench_full(now), s) for s in members
                if s != slot and s in sides and self._control_can_come(s, side_hp, now)]
        full = [(seconds, s) for seconds, s in full if seconds >= BENCH_FULL]
        if full:
            return max(full)[1]
        return None

    def control_main(self, dealers):
        """
        The damage dealer kept on the field: the best element against the enemies of the stage (Element.restraint
        summed over combat_enemy_elements(), each element once), the first of the team in slot order when equal or
        not known. Against the boss alone it was worse: 塑流圜影VII 12-04 with 末音 kept for its wood boss (lightning
        0, wind -25 %), the first wave (ice and wood) took 143 s against 105-120 s with 涂山小玉, the boss lost HP
        slower too; summed, VII keeps 涂山小玉 (wood -25 %, ice +25 %).

        Args:
            dealers (list[int]): Slots of the damage dealers that may come, in slot order

        Returns:
            int: Its slot
        """
        enemies = self.combat_enemy_elements()
        if not enemies:
            return dealers[0]
        from tasks.combat.keywords import Element

        def score(slot):
            element = self._control_members[slot].profile.element
            try:
                attack = Element.find(element)
            except Exception:
                return 0
            return sum(attack.against(enemy) for enemy in set(enemies))

        # max() keeps the first of equal scores: slot order
        main = max(dealers, key=score)
        if self._control_main_logged != main:
            self._control_main_logged = main
            names = ', '.join(f'{self._control_members[s].name} {score(s):+d}' for s in dealers)
            logger.info(f'Main damage dealer against elements {enemies}: '
                        f'{self._control_members[main].name} ({names})')
        return main

    _control_main_logged = None

    def _control_skill_spent(self, member, now):
        """
        Returns:
            bool: If the skill of the member on the field has no charge left now: by the button, else by the data
        """
        if 'skill' in self._control_pending:
            return False
        reading = member.reading
        if reading is not None:
            if reading < SKILL_DIM:
                return True
            if reading >= SKILL_BRIGHT:
                return False
        return member.charges(now) <= 0

    def _control_scout(self, member, sides, side_hp, here, now):
        """
        The team is not known yet: each slot comes on the field once, its member identified and its skill cast, then
        the next one. A slot not identified after SCOUT_STAY on the field leaves the fight on the generic rotation.

        Returns:
            int | None:
        """
        unknown = [s for s in range(1, self._control_size + 1) if s not in self._control_members]
        current = self._control_slot
        failed = [s for s in unknown
                  if self._control_seen.get(s, 0.) + (here if s == current else 0.) >= SCOUT_STAY]
        if failed:
            names = {s: m.name for s, m in sorted(self._control_members.items())}
            logger.warning(f'Slots {failed} not identified (known {names}, votes {self._control_team.votes}): '
                           f'the generic rotation for this fight')
            self._control_generic = True
            return None
        if member is None or (here < SCOUT_STAY and not self._control_skill_spent(member, now)):
            # Identifying the one on the field, or its skill still to cast
            return None
        for s in unknown:
            if s != current and s in sides and self._control_can_come(s, side_hp, now):
                return s
        return None

    """
    One look, one input
    """

    def _control_wind_up(self, now):
        """
        An enemy's attack to dodge by its wind-up: its red ring small on the enemy or its cross flashing, the dodge at
        once (tasks/combat/technique.py wind_up). One dodge a wind-up.

        Returns:
            bool: If the dodge was sent
        """
        from tasks.combat.technique import RING_REST, wind_up
        if now - self._control_wind_up_at < RING_REST:
            return False
        stage = wind_up(self.device.image, color='red')
        if stage not in ('cross', 'ring'):
            return False
        from tasks.combat.field import FIGHT_EVADE
        self._control_wind_up_at = now
        self._control_evade_until = now + TELEGRAPH_EVADE_COOLDOWN
        self._control_last_evade_at = now
        logger.info(f'Wind-up {stage}: dodge')
        self.control_release()
        self.control_tap(FIGHT_EVADE)
        return True

    def control_step(self, bars, approach=False, throttle=False, no_burst=False):
        """
        One look of the fight by hand and the one input it calls for.

        Args:
            bars (list[EnemyBar]): Enemies on this look
            approach (bool): 前往调查 shows and nothing to fight: walk to it
            throttle (bool): Stage 2 WorldBoss weakening (near `catch_hp`): release holds, suppress
                skills / ultimates / kibo bursts / offensive switches, and use spaced light basic taps
            no_burst (bool): Suppress ultimate and kibo bursts even during Stage 1 weakening so
                over-leveled teams do not burst a WorldBoss from >50% straight to 0%

        Returns:
            str: The input made
        """
        from tasks.combat.field import (
            FIELD_SWITCH_HP, FIGHT_ATTACK, FIGHT_COUNTER, FIGHT_EVADE, FIGHT_KIBO, FIGHT_LOCKON, FIGHT_SKILL,
            FIGHT_ULTIMATE, JOYSTICK_RADIUS,
        )
        now = time.time()
        record = self._control_record
        if self._control_last:
            record.gaps.append(now - self._control_last)
        self._control_last = now
        record.looks += 1
        if self._control_record_ocr:
            clock = self.control_clock()
            wave = self.control_wave()
            damage = self.control_damage()
        else:
            clock = wave = damage = None
        hp = self.hp_ratio() if self.is_hp_bar() else None
        combo = self.is_combo()
        # Combat 2.0 observations: telegraph flash, boss HP-lock, break gauge, elemental marks
        telegraph = 'none' if approach else self.control_detect_telegraph()
        boss_hp = None if approach else self.control_boss_hp()
        hit_active = bool(combo or self._control_last_action in OFFENSIVE_ACTIONS)
        hp_locked = self._control_update_hp_lock(boss_hp, hit_active, now, adds_present=len(bars) >= 2)
        boss_broken = (not approach) and (not hp_locked) and self.control_boss_broken(boss_hp=boss_hp)
        mark_primed = (not approach) and (not hp_locked) and hp is not None and self.control_elemental_mark()
        suppress_burst = bool(no_burst or hp_locked)
        burst_window = (not suppress_burst) and (not throttle) and (boss_broken or mark_primed)
        # The energy of the member on the field, recorded: members come back with their ultimate charged
        ultimate_fill = self.control_ultimate_fill() if hp is not None else None
        kibo_fill = self.control_kibo_fill() if hp is not None else None
        ultimate = self.is_ultimate_ready()
        kibo = self.is_kibo_ready()
        top = max((bar.w for bar in bars if bar.y < 80), default=0)

        ultimate_taken = self._control_track('ultimate', ultimate, now)
        self._control_track('kibo', kibo, now)
        member = self.control_who(now) if self.control_kits else None
        if ultimate_taken:
            # The animation of the ultimate
            self._control_stay = now + ULTIMATE_STAY
            self._control_ultimate = (self._control_slot, now)
            if member is not None and member.rotation is not None:
                member.rotation.took('ultimate', now)
        self._control_state(member)
        reading = None
        if member is not None and ultimate_fill is not None:
            member.fill = ultimate_fill
        if member is not None:
            # The HUD shown: no HP bar is an animation over it, its skill button too
            reading = self.control_skill_reading(member) if hp is not None else None
            member.reading = reading
            allow_skill = not throttle and (not hp_locked or member.is_support)
            skill = self.control_skill_due(member, reading, now) if allow_skill else False
        else:
            skill = (not throttle and not hp_locked and self._field_skill.reached()
                     and now - self._control_arrived >= IDENTIFY_WAIT and now >= self._control_transit)
        # The order of the member on the field, not while weakening a boss
        rotation = member.rotation if member is not None and not throttle and not approach else None
        if rotation is not None and hp is None:
            # An animation over the HUD takes no input: no tap of its chain, the quick heavy attack comes after it
            rotation.hidden(now)
            rotation = None
        plan = self.control_plan(member, now, ultimate=ultimate and not suppress_burst) if (
            not approach and not throttle) else None
        if plan is not None and rotation is not None and 'switch' not in self._control_pending and rotation.busy(now):
            # Its chain or the heavy attack after it first
            plan = None
        main_slot = (self._control_main_slot(now)
                     if (burst_window or self._control_rotation_runner is not None) else None)
        # A held attack: the empowered attacks of a state (涂山小玉 与君结缘), a heavy attack derived after a skill
        state_hold = self.control_state_hold and member is not None and member.profile.state_hold \
            and now < member.state_until - STATE_MARGIN
        hold = (not throttle) and (
            (rotation is not None and rotation.holding(now)) or
            self.control_attack == 'hold' or state_hold
            or (now < self._control_followup and self._control_followup_hold)
        )
        if not hold and self._control_rotation_runner is None:
            self.control_release()

        hp_dropped = (
            self._control_slot is not None
            and self._control_slot == self._control_prev_slot
            and hp is not None
            and self._control_prev_hp is not None
            and (self._control_prev_hp - hp) >= 0.03
        )
        self._control_prev_slot = self._control_slot
        self._control_prev_hp = hp
        want_boss_evade = bool(
            self._control_is_boss
            and not throttle
            and (hp_dropped or (combo and now - self._control_last_evade_at >= 3.8))
        )
        # Weakening a boss to its catch threshold: a member tagging in hits with its entry skill, only for a member
        # about to fall
        low_swap_slot = self._control_low_hp_swap_slot(hp, now) if (
            not self._control_generic and (not throttle or (hp is not None and hp < THROTTLE_SWAP_HP))) else None
        action = 'attack'
        if approach and not bars:
            self.control_release()
            self.joystick_hold(dx=0, dy=-JOYSTICK_RADIUS, duration=1.)
            action = 'approach'
        elif self._control_rotation_runner is not None and not throttle:
            state = RotationState(
                now=now,
                ult_ready=bool(ultimate and not suppress_burst and self._control_wants('ultimate', ultimate, now)),
                skill_ready=bool(skill and not hp_locked),
                kibo_ready=bool(kibo and not suppress_burst and self._control_wants('kibo', kibo, now)),
                hp_locked=hp_locked,
                telegraph=telegraph,
                boss_broken=boss_broken,
                mark_primed=mark_primed,
                low_hp=bool(hp is not None and hp < FIELD_SWITCH_HP),
                active_slot=self._control_slot,
                main_slot=main_slot,
            )
            step = self._control_rotation_runner.next_action(state)
            action = self._control_exec_rotation(
                step, member, reading, hp, ultimate, kibo, skill, suppress_burst, hp_locked, now,
            )
        elif self.control_wind_up and not throttle and self._control_wind_up(now):
            action = 'evade'
        elif self.control_joint and not throttle and self.appear(FIGHT_JOINT):
            # 星结合击: the kibo joins in, a burst on the broken stance
            self.control_release()
            self.control_tap(get_button(FIGHT_JOINT))
            action = 'joint'
        elif (telegraph == 'red' or want_boss_evade) and not throttle and now >= self._control_evade_until:
            # Not while weakening a boss to its catch threshold: a perfect dodge answers with a counter of its own
            # (live 12-20: 森彩灵蝶 at 18 % finished by the counter cut-in, the catch lost)
            # Red telegraph flash or boss reactive/i-frame dodge: trigger limit evade (极限闪避)
            self.control_release()
            self.control_tap(FIGHT_EVADE)
            self._control_evade_until = now + TELEGRAPH_EVADE_COOLDOWN
            self._control_last_evade_at = now
            action = 'evade'
        elif telegraph == 'gold' and not throttle and now >= self._control_counter_until:
            # Gold telegraph flash: trigger counter / parry (反制)
            self.control_release()
            self.control_tap(FIGHT_COUNTER)
            self._control_counter_until = now + TELEGRAPH_COUNTER_COOLDOWN
            action = 'counter'
        elif low_swap_slot is not None and self.control_switch_to(low_swap_slot, now):
            logger.info(f'Low-HP tracked swap from {hp:.0%} -> slot {low_swap_slot}')
            action = 'switch'
        elif ((self._control_generic and hp is not None and hp < FIELD_SWITCH_HP)
              or (not throttle and self._control_generic)) and self.field_switch(hp):
            # Generic rotation fallback when team slots are not resolved
            self.control_release()
            if not (hasattr(self, 'is_field_locked_on') and self.is_field_locked_on()):
                self._manual_locked = False
            self._control_transit = now + SWITCH_ACK
            action = 'switch'
        elif (rotation is not None and plan is None and now >= self._control_followup
              and (self._manual_locked or not bars)):
            step = rotation.next_action(
                now, hp_locked=hp_locked, skill_ready=skill,
                ult_ready=not suppress_burst and self._control_wants('ultimate', ultimate, now),
                kibo_ready=not suppress_burst and self._control_wants('kibo', kibo, now))
            action = self._control_exec_rotation(
                step, member, reading, hp, ultimate, kibo, skill, suppress_burst, hp_locked, now)
            rotation.sent(step, now)
        elif burst_window and self._control_wants('ultimate', ultimate, now):
            # Burst window (broken boss or primed elemental mark): Ultimate -> Resonance Skill -> Kibo -> Main DPS
            self.control_tap(FIGHT_ULTIMATE)
            self._control_sent('ultimate', now)
            action = 'ultimate'
        elif burst_window and skill:
            if member is not None:
                self.control_skill_tap(member, reading, now)
            else:
                self.control_tap(FIGHT_SKILL)
            self._field_skill.reset()
            action = 'skill'
        elif burst_window and self._control_wants('kibo', kibo, now):
            self.control_tap(FIGHT_KIBO)
            self._control_sent('kibo', now)
            action = 'kibo'
        elif (burst_window and main_slot is not None and main_slot != self._control_slot
              and now - self._control_arrived >= FIELD_STAY and 'switch' not in self._control_pending
              and self.control_switch_to(main_slot, now)):
            action = 'switch'
        elif plan is not None and self.control_switch_to(plan, now):
            action = 'switch'
        elif throttle:
            if not self._manual_locked and bars:
                self.control_tap(FIGHT_LOCKON)
                self._manual_locked = True
                action = 'lockon'
            elif now >= self._control_throttle_next:
                self.control_tap(FIGHT_ATTACK)
                self._control_throttle_next = now + THROTTLE_TAP_PAUSE
                action = 'attack'
            else:
                action = 'wait'
        elif now < self._control_followup:
            # The follow-up of a skill or an entry: attack, or the attack held
            if self._control_followup_hold:
                self.control_hold()
                action = 'hold'
            else:
                self.control_tap(FIGHT_ATTACK)
                action = 'followup'
        elif not suppress_burst and self._control_wants('ultimate', ultimate, now):
            self.control_tap(FIGHT_ULTIMATE)
            self._control_sent('ultimate', now)
            action = 'ultimate'
        elif not suppress_burst and self._control_wants('kibo', kibo, now):
            self.control_tap(FIGHT_KIBO)
            self._control_sent('kibo', now)
            action = 'kibo'
        elif skill:
            if member is not None:
                self.control_skill_tap(member, reading, now)
            else:
                self.control_tap(FIGHT_SKILL)
            self._field_skill.reset()
            action = 'skill'
        elif not self._manual_locked and bars:
            self.control_tap(FIGHT_LOCKON)
            self._manual_locked = True
            action = 'lockon'
        else:
            if hold:
                self.control_hold()
                action = 'hold'
            else:
                self.control_tap(FIGHT_ATTACK)
        if rotation is not None and action in ('evade', 'counter', 'joint', 'switch'):
            rotation.interrupted()
        self._control_last_action = action
        record.count(record.actions, action)
        self.device.stuck_record_clear()
        self._control_write([round(now - record.start, 3), round(record.gaps[-1], 3) if record.gaps else '',
                             clock, f'{wave[0]}/{wave[1]}' if wave else '', damage, len(bars), top,
                             None if hp is None else round(hp, 2), int(combo), int(ultimate), int(kibo), action,
                             self._control_slot, member.hero if member is not None else '',
                             '' if reading is None else round(reading, 2), '' if plan is None else plan,
                             '' if ultimate_fill is None else round(ultimate_fill, 2),
                             '' if kibo_fill is None else round(kibo_fill, 2)])
        return action
