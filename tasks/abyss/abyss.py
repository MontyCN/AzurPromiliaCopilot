import inspect
import re
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.abyss.combat.asset import (
    ABYSS_APPROACH, ABYSS_BUFF_CLOSE, ABYSS_DEFEAT, ABYSS_EXIT, ABYSS_GOAL, ABYSS_RESULT_BACK, ABYSS_RESULT_WON,
    ABYSS_ROOM_CLEAR,
)
from assets.abyss.page.asset import (
    ABYSS_PRESET, ABYSS_PRESET_CHECK, ABYSS_REWARDS_CHECK, ABYSS_STAGES_CHECK, ABYSS_START, ABYSS_TEAM_EMPTY,
)
from assets.abyss.stage.asset import ABYSS_STAGE_LOCK
from assets.base.popup.asset import POPUP_CANCEL, POPUP_CONFIRM
from assets.base.page.asset import MENU_BACK
from assets.combat.finish.asset import DEFEAT_EXIT
from module.base.button import ClickButton
from module.base.lang import game_lang
from module.base.server_day import server_day
from module.ocr.ocr import Digit, DigitCounter, Ocr
from module.ui.draggable_list import DragList
from tasks.abyss.keywords import AbyssBuff, AbyssMode, AbyssStage, AbyssText
from tasks.base.page import page_abyss, page_abyss_stages
from tasks.combat.combat import Combat
from tasks.combat.controller import parse_clock

# Name labels of the modes on the mode page, they float a little with the 3D ring
OCR_ABYSS_MODES = (60, 240, 1200, 560)
# From the top left of a mode's label (its pill, or its big title once brought forward): a point on its tablet
MODE_TABLET = (-60, -110)
# The toast of a locked mode above the ring, 需要通关上一难度才能解锁 (AbyssText notice_ui_abyys_3)
OCR_ABYSS_TOAST = (440, 100, 840, 145)
# A mode label that moved less than this between two reads: the ring of the page stands still. It turns in when the
# page opens and after a lost fight it turned for 12 s, clicks on its moving labels open nothing (live 12-04)
LABEL_STILL = 12
# Title of the stage list, the name of the mode
OCR_ABYSS_TITLE = (60, 70, 330, 130)
# Labels under the stage cards, e.g. "塑流圜影IV"
OCR_ABYSS_CARDS = (0, 440, 1280, 600)
# Stars of the mode under the cards, e.g. "3/21"
OCR_ABYSS_STARS = (732, 598, 828, 634)
# TIME on BATTLE RESULTS: the game clock the stage took, "TIME: 0:24"
OCR_ABYSS_RESULT_TIME = (740, 372, 900, 408)
# Level of the boss on the stage panel, "Lv.40" left of its name
OCR_ABYSS_BOSS_LEVEL = (512, 358, 600, 390)
# Preset numbers ("01") in the preset list over the stage panel
OCR_ABYSS_PRESETS = (40, 120, 120, 640)
# The state column of the milestone rows: 领取 / 进行中
OCR_ABYSS_REWARD_STATES = (900, 95, 1050, 640)
# The stage list of a mode: cards I-VII from left to right, five on screen. Drags start on the cards.
# Drags away from the edges of the screen: one from x 30 did not move the list (live 12-04)
ABYSS_CARD_LIST = DragList('ABYSS_CARD_LIST', area=(100, 150, 1180, 600), direction='right')
# Cards are 250 px apart (labels at x 211, 461, 711, 962, 1215 when the list opens)
CARD_SPACING = 250
# From the top left of a card's label text: where its lock is searched, where the card is tapped
CARD_LOCK = (50, -175, 105, -120)
CARD_TAP = (75, -150)
# From the top left of a card's label text: its three stars (gold when earned, dark gray when not), the middle of
# its first-clear box (gold with a red badge when ready, gray before the first clear, a check once claimed)
CARD_STAR_BAND = (-20, -24, 95, -3)
CARD_BOX = (137, -15)
# A star is ~19 columns wide, a gap of a single empty column or two is inside one (its thin arms)
STAR_WIDTH = 8
STAR_GAP = 2
# Pixels of a box ready to claim (live 12-04: 713)
BOX_PIXELS = 200
# The red badge of 奖励馈赠 when a milestone is ready
REWARDS_BADGE = (938, 620, 958, 640)
# The member slots of the stage panel, three silhouettes with a + when empty
TEAM_SLOTS = (740, 320, 1200, 390)
# Dual-team stage panel (恒溯圜影 / 汐变圜影): Team 1 (top banner) & Team 2 (bottom banner).
# TODO(live-verify): verify exact y-offsets and Team-2 tab coordinates on live device once 塑流圜影Ⅶ is cleared.
TEAM_SLOTS_DUAL = (
    (740, 225, 1200, 295),
    (740, 425, 1200, 495),
)
# Click targets to focus Team 1 / Team 2 before opening 预设编队 in dual-team modes
TEAM_TABS = (
    ClickButton((775, 245, 825, 285), name='ABYSS_TEAM_1'),
    ClickButton((775, 425, 825, 465), name='ABYSS_TEAM_2'),
)
# 继续 / 続ける of the page QUEST CLEARED, right of 一时离脱 and 再挑战
ABYSS_ROOM_NEXT = ClickButton((790, 610, 1010, 662), name='ABYSS_ROOM_NEXT')
# The question before a fight with a team that is not full, CN then JP (現在の編成が満員ではありません)
OCR_ABYSS_CONFIRM_BODY = Ocr((240, 320, 1040, 390), name='OCR_ABYSS_CONFIRM_BODY')
TEAM_NOT_FULL_WORDS = ('未满', '未滿', '満員ではありません')
# The question when the stage is left: keep its progress, CN then JP
SAVE_PROGRESS_WORDS = ('进度', '進度', '進行度')
# The question on entering with a stage in progress, CN then JP
RESUME_WORDS = ('进行中的挑战', '進行中のチャレンジ')
# The right button of that dialog (保存并退出 / 保存して終了), where the confirm button of every dialog is
ABYSS_SAVE_EXIT = ClickButton((765, 447, 990, 477), name='ABYSS_SAVE_EXIT')
# The left button of the question on entering, 放弃挑战 / 挑戦放棄: the progress saved is dropped, the stage starts at
# its first room the next time
ABYSS_GIVE_UP = ClickButton((570, 450, 720, 477), name='ABYSS_GIVE_UP')
# The stage saved, under the question: 当前进度：恒溯圜影VII·第2间 / 現在の進行度：悠久の円環Ⅰ·第2室
OCR_ABYSS_SAVED_STAGE = Ocr((480, 360, 880, 392), name='OCR_ABYSS_SAVED_STAGE')
# The X at the top right of a dialog
ABYSS_DIALOG_CLOSE = ClickButton((1008, 246, 1052, 280), name='ABYSS_DIALOG_CLOSE')
# Boss level boxes on dual-team stage panel (Team 1 top row, Team 2 bottom row)
OCR_ABYSS_BOSS_LEVEL_DUAL = (
    (512, 260, 600, 295),
    (512, 460, 600, 495),
)
# Stage title on the left of page_abyss_prepare (fallback for stage opening check)
OCR_ABYSS_PREPARE_TITLE = (60, 125, 340, 185)
# Top-left fight HUD banner showing room index, e.g. '塑流圜影V 第1间' / '恒溯圜影I 第2间'
OCR_ABYSS_ROOM = (70, 26, 360, 64)
# Mode 3 (汐变圜影) selectable buff cards & confirm button (TODO(live-verify) on live Mode 3 unlock)
OCR_ABYSS_BUFF_CHOICE = (220, 160, 1060, 580)
ABYSS_BUFF_CONFIRM = ClickButton((560, 590, 720, 640), name='ABYSS_BUFF_CONFIRM')
# Ordered Abyss modes from abbys_mode: 1 塑流圜影 (1 team), 2 恒溯圜影 (2 teams), 3 汐变圜影 (2 teams, rotating)
ABYSS_MODE_IDS = (1, 2, 3)
# The check mark of a preset row, from the top left of its number
PRESET_APPLY = (453, 9)
# A stage that gained nothing this many times in a row waits for the team to grow, or for MISS_DAYS days
MISS_TIMES = 2
MISS_DAYS = 2
ROMAN = ['', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII']
# OCR of the numerals: Ⅱ comes as II, a small I as l, | or 1
NUMERAL_TABLE = str.maketrans({'Ⅰ': 'I', 'Ⅱ': 'II', 'Ⅲ': 'III', 'Ⅳ': 'IV', 'Ⅴ': 'V', 'Ⅵ': 'VI', 'Ⅶ': 'VII',
                               'l': 'I', '|': 'I', '1': 'I', 'i': 'I', 'v': 'V',
                               # Greek iota, JP question of a stage in progress (悠久の円環Ι)
                               '\u0399': 'I'})
_ROOM_INDEX_RE = re.compile(r'第\s*(\d+)\s*[间間室]')
_BUFF_STRIP_TAGS_RE = re.compile(r'<[^>]+>')
_UNIVERSAL_BUFF_KEYWORDS = (
    ('全队', 4),
    ('暴击', 3),
    ('伤害提升', 3),
    ('最终伤害', 3),
    ('攻击力', 2),
    ('星决', 2),
    ('架势', 2),
    ('印记', 2),
)


class AbyssOverToday(Exception):
    """
    The question of a stage in progress came up on the way into 日渡尘影 after a loss today: the modes are not
    reachable without going on from the stage, the run of the day ends (12-21: a resumed stage lost, the way to
    page_abyss closed the question and tapped 日渡尘影 again until GameTooManyClickError).
    """
    pass


@dataclass(frozen=True)
class AbyssModeInfo:
    """Mode metadata derived from game tables (abbys_mode / abbys_level / abbys_time / abbys_direct_pass)."""
    id: int
    name: str
    mode: AbyssMode
    teams: int
    rotating: bool
    unlock_stage_id: Optional[int]
    direct_pass: Tuple[Tuple[int, int], ...]
    stage_ids: Tuple[int, ...]
    rotation_id: Optional[int] = None
    max_stars: int = 21

    @property
    def is_dual_team(self) -> bool:
        return self.teams >= 2

    @property
    def active(self) -> bool:
        return bool(self.stage_ids)


def abyss_mode_stages(mode: AbyssMode, now=None) -> List[AbyssStage]:
    """
    Stages of ``mode`` in order. Works for both fixed modes (1 塑流圜影, 2 恒溯圜影)
    and rotating mode (3 汐变圜影, resolved via ``AbyssRotation.current(now)``).
    """
    return list(mode.stage_keywords(now))


def abyss_mode_registry(now=None) -> Dict[int, AbyssModeInfo]:
    """
    Build the full registry of all three 日渡尘影 modes from generated game-data keywords:
      - 1: 塑流圜影 (single-team, fixed 7 stages, Preset)
      - 2: 恒溯圜影 (dual-team, fixed 7 stages, Preset + SecondPreset, unlocks after 10007)
      - 3: 汐变圜影 (dual-team rotating season, Preset + SecondPreset, unlocks after 20007, direct_pass)
    """
    registry: Dict[int, AbyssModeInfo] = {}
    for mode_id in ABYSS_MODE_IDS:
        mode = AbyssMode.find(mode_id)
        stages = abyss_mode_stages(mode, now=now)
        rotation = mode.rotation(now) if mode.rotating else None
        unlock = mode.unlock_stage
        registry[mode_id] = AbyssModeInfo(
            id=mode.id,
            name=mode.cn,
            mode=mode,
            teams=mode.teams,
            rotating=mode.rotating,
            unlock_stage_id=unlock.id if unlock is not None else None,
            direct_pass=tuple(mode.direct_pass),
            stage_ids=tuple(s.id for s in stages),
            rotation_id=rotation.id if rotation is not None else None,
            max_stars=sum(s.max_stars for s in stages) if stages else 21,
        )
    return registry


def abyss_stage_metadata(stage: AbyssStage) -> dict:
    """
    Structured stage & room metadata helper for single-team and dual-team stages.
    """
    rooms = []
    for idx, room in enumerate(stage.rooms, start=1):
        rooms.append({
            'room_index': idx,
            'dungeon_id': room.dungeon_id,
            'level': room.level,
            'time_limit': room.time_limit,
            'recommended_elements': tuple(room.elements),
            'enemy_elements': tuple(room.enemy_elements),
            'boss': room.boss,
            'buff_choices': tuple(room.buff_choices),
        })
    return {
        'id': stage.id,
        'name': stage.cn,
        'mode': stage.mode,
        'index': stage.index,
        'rotation': stage.rotation,
        'teams': stage.teams,
        'is_dual_team': stage.teams >= 2,
        'level': stage.level,
        'levels': tuple(stage.levels),
        'time_limit': stage.time_limit,
        'max_stars': stage.max_stars,
        'environment_buff': stage.environment_buff,
        'has_buff_choice': any(bool(r['buff_choices']) for r in rooms),
        'rooms': tuple(rooms),
        'stars': tuple(stage.stars),
    }


def abyss_direct_pass_skip(mode: AbyssMode, best_three_stars: int) -> int:
    """
    Number of leading floors auto-cleared with 3 stars via ``abbys_direct_pass`` when a new
    汐变圜影 rotation begins (e.g. 7 -> skip 4, 6 -> skip 3; 0 for fixed modes or best < 6).
    """
    return mode.skip(best_three_stars)


def abyss_direct_pass_floors(cards: Dict[int, 'AbyssCard'], stages: List[AbyssStage], mode: AbyssMode) -> List[int]:
    """
    Recognize leading floors that were auto-cleared via ``abbys_direct_pass`` (3 stars already
    earned on leading stages ``1..skip`` matching one of ``mode.direct_pass`` thresholds while
    stage ``skip + 1`` is unlocked with 0 stars).

    Returns:
        list[int]: 1-based stage indices skipped by direct pass, or ``[]`` if not applicable
    """
    if not mode.direct_pass or not stages:
        return []
    skip_counts = sorted({skip for _, skip in mode.direct_pass if skip > 0}, reverse=True)
    for skip in skip_counts:
        if skip >= len(stages):
            continue
        leading_ok = all(
            idx in cards and cards[idx].locked is False and cards[idx].stars == 3
            for idx in range(1, skip + 1)
        )
        next_idx = skip + 1
        next_open = next_idx in cards and cards[next_idx].locked is False and cards[next_idx].stars == 0
        if leading_ok and next_open:
            return list(range(1, skip + 1))
    return []


def parse_abyss_room_index(text: str) -> Optional[int]:
    """Parse 0-based room index from fight HUD header ('塑流圜影V 第1间' -> 0, '恒溯圜影I 第2间' -> 1)."""
    match = _ROOM_INDEX_RE.search(text or '')
    if not match:
        return None
    room_no = int(match.group(1))
    return room_no - 1 if room_no >= 1 else None


def abyss_pick_buff(stage: AbyssStage, room_index: int = 0, team_elements: Tuple[int, ...] = ()) -> Optional[AbyssBuff]:
    """
    Select the strongest buff from a stage room's ``buff_choices`` (Mode 3 汐变圜影).
    Returns ``None`` if the room has no selectable buff choices.
    """
    if not stage.rooms or not (0 <= room_index < len(stage.rooms)):
        return None
    choices = stage.rooms[room_index].buff_choices
    if not choices:
        return None
    candidates = [AbyssBuff.find_or_none(buff_id) for buff_id in choices]
    candidates = [buff for buff in candidates if buff is not None]
    if not candidates:
        return None

    element_abbrs = []
    if team_elements:
        from tasks.combat.keywords import Element
        for elem_id in team_elements:
            elem = Element.find_or_none(elem_id)
            if elem is not None and elem.abbr:
                element_abbrs.append(elem.abbr)

    def score(buff: AbyssBuff) -> Tuple[int, int]:
        text = _BUFF_STRIP_TAGS_RE.sub('', buff.desc_choice or buff.desc or '')
        pts = 0
        for abbr in element_abbrs:
            if f'{abbr}属性' in text:
                pts += 10
        for token, weight in _UNIVERSAL_BUFF_KEYWORDS:
            if token in text:
                pts += weight
        # Preserve table order on tie
        return pts, -choices.index(buff.id)

    return max(candidates, key=score)


def misses_load(text):
    """
    Args:
        text (str): Abyss.Misses, "stage:times:level:day" joined by ";"

    Returns:
        dict[int, tuple[int, int, str]]: Stage id to (times in a row, weakest team level then, game day of the last)
    """
    misses = {}
    for item in text.split(';'):
        try:
            stage, times, level, day = item.split(':')
            misses[int(stage)] = (int(times), int(level), day)
        except ValueError:
            continue
    return misses


def parse_saved_stage(text, now=None):
    """
    Args:
        text (str): OCR of OCR_ABYSS_SAVED_STAGE, e.g. '当前进度：恒溯圜影VII·第2间'

    Returns:
        tuple[AbyssStage | None, int]: The stage with its progress saved, None if not readable, and its room (from 0)
    """
    text = re.sub(r'^.*?[:：]', '', text.replace(' ', ''))
    room = parse_abyss_room_index(text) or 0
    label = re.split(r'[·・.，,、]?第', text)[0]
    for mode_id in ABYSS_MODE_IDS:
        mode = AbyssMode.find(mode_id)
        index = card_numeral(label, mode)
        if index is None:
            continue
        for stage in abyss_mode_stages(mode, now=now):
            if stage.index == index:
                return stage, room
    return None, room


def misses_dump(misses):
    return ';'.join(f'{stage}:{times}:{level}:{day}' for stage, (times, level, day) in sorted(misses.items()))


def mode_match(text, mode):
    """
    Args:
        text (str): OCR of a label, e.g. '·塑流圜影V' (the dot of the label pill comes first)
        mode (AbyssMode):

    Returns:
        tuple[str, str] | None: The name of the language the label is in, and the text from the mode name on,
            None if it is not about the mode.
            The third character of the CN name comes back as 圜 園 圆 圈, the first two are read right
    """
    text = text.replace(' ', '')
    for name in (mode.cn, mode.jp):
        if not name:
            continue
        start = text.find(name[:2])
        if 0 <= start <= 2:
            return name, text[start:]
    return None


def mode_text(text, mode):
    """
    Returns:
        str | None: The text from the mode name on, None if it is not about the mode.
    """
    match = mode_match(text, mode)
    return match[1] if match else None


# The big white numeral over the top of a stage card, from the top left of its label: where it is searched
CARD_NUMERAL = (5, -300, 115, -225)
# Columns of the glyph of a numeral are separated by gaps: a bar of I is 4 to 6 px wide, the left arm of a V 8 or more
CARD_NUMERAL_BRIGHT = 225
CARD_NUMERAL_ARM = 8


def card_numeral_glyph(image, label):
    """
    The numeral of a stage card read from the big white glyph over the card, by its strokes: I II III are bars,
    V is a wide left arm and a thin right arm, IV has a bar before the V, VI and VII bars after it.

    Args:
        image (np.ndarray): Screenshot, RGB
        label (tuple[int, int, int, int]): OCR box of the card label

    Returns:
        int | None: 1 to 7, None if the glyph is not whole on the screen or its strokes are not those of a numeral
    """
    x, y = label[:2]
    x1, y1, x2, y2 = x + CARD_NUMERAL[0], y + CARD_NUMERAL[1], x + CARD_NUMERAL[2], y + CARD_NUMERAL[3]
    if x1 < 0 or y1 < 0 or x2 > image.shape[1] or y2 > image.shape[0]:
        return None
    gray = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2GRAY)
    mask = (gray >= CARD_NUMERAL_BRIGHT).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    filled = (mask.sum(axis=0) >= 4).tolist() + [False]
    widths = []
    start = None
    for i, column in enumerate(filled):
        if column and start is None:
            start = i
        elif not column and start is not None:
            widths.append(i - start)
            start = None
    arm = next((i for i, w in enumerate(widths) if w >= CARD_NUMERAL_ARM), None)
    if arm is None:
        # Bars only: I II III
        return len(widths) if 1 <= len(widths) <= 3 else None
    before, after = arm, len(widths) - arm - 2
    if len(widths) < arm + 2:
        return None
    if before == 1 and after == 0:
        return 4
    if before == 0 and 0 <= after <= 2:
        return 5 + after
    return None



def card_numeral(text, mode):
    """
    Args:
        text (str): OCR of a card label, e.g. '塑流圜影IV'
        mode (AbyssMode):

    Returns:
        int | None: 1 to 7, None if the text is no stage of the mode or its numeral is not readable
    """
    match = mode_match(text, mode)
    if match is None:
        return None
    # The numeral follows the last character of the name: 塑流圜影IV, 創流の円環Ⅳ
    name, text = match
    _, sep, suffix = text.partition(name[-1])
    if not sep:
        return None
    suffix = suffix.translate(NUMERAL_TABLE)
    if suffix in ROMAN[1:]:
        return ROMAN.index(suffix)
    return None


# The gold of an earned star: saturation 40-70 on the cloud stream (its colours come washed out, since 12-07 no star
# of I-VI was read), 80+ on the phone; the gray-blue scenery around it has saturation ~20
GOLD_SATURATION = 32
GOLD_VALUE = 170


def gold_pixels(image, area, saturation=80, value=150):
    """
    Pixels of the gold of an earned star or of a first-clear box ready to claim

    Args:
        image (np.ndarray): Screenshot, RGB
        area (tuple[int, int, int, int]):
        saturation (int): Lowest saturation of the gold (the abyss passes GOLD_SATURATION for the cloud stream)
        value (int): Lowest value of the gold

    Returns:
        int:
    """
    x1, y1, x2, y2 = area
    hsv = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    return int(((h >= 12) & (h <= 35) & (s >= saturation) & (v >= value)).sum())


def dark_pixels(image, area):
    """
    Pixels of the dark gray of a star not earned
    """
    x1, y1, x2, y2 = area
    gray = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2GRAY)
    return int((gray <= 80).sum())


def red_pixels(image, area):
    """
    Pixels of the red of a badge
    """
    x1, y1, x2, y2 = area
    hsv = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    return int((((h <= 8) | (h >= 170)) & (s >= 120) & (v >= 150)).sum())


@dataclass
class AbyssCard:
    # 1 to 7
    index: int
    # OCR box of its label
    label: Tuple[int, int, int, int]
    # None if its lock is off screen
    locked: Optional[bool]
    # Stars earned, None if not readable
    stars: Optional[int] = None
    # The first-clear box is gold, ready to claim
    box: bool = False

    @property
    def button(self):
        x, y = self.label[0] + CARD_TAP[0], self.label[1] + CARD_TAP[1]
        return ClickButton((x - 20, y - 20, x + 20, y + 20), name=f'ABYSS_CARD_{ROMAN[self.index]}')

    @property
    def box_button(self):
        x, y = self.label[0] + CARD_BOX[0], self.label[1] + CARD_BOX[1]
        return ClickButton((x - 18, y - 18, x + 18, y + 18), name=f'ABYSS_BOX_{ROMAN[self.index]}')

    def state(self):
        """
        What two reads of the list must agree on, the label a few pixels apart
        """
        return round(self.label[0] / 8), self.locked, self.stars, self.box


class AbyssUI(Combat):
    """
    The pages of 日渡尘影: the mode page, the stage list of a mode, the stage panel with its team, its fight and the
    star milestones (奖励馈赠).

    A fight costs nothing (no stamina, no chest, no attempt count: 7 fights with 30 stamina on 12-04). 日渡尘影 has
    no auto battle, not even on a cleared stage (V fought again on 12-04): every fight is by hand
    (Combat.combat_manual_step).
    """
    combat_manual_reason = '日渡尘影 has no auto battle, not even on a cleared stage: fight by hand'
    combat_auto_exists = False
    # Stars are time goals: a 完美闪避 at a wind-up keeps the member on the attack, 星结合击 bursts a broken stance
    control_wind_up = True
    control_joint = True
    # Current stage / room / season clock context for dual-team stages and Mode 3 rotations
    _abyss_stage = None
    _abyss_room_index = 0
    _abyss_room_check_needed = False
    _abyss_expected_stars = 21
    _abyss_now = None
    _abyss_selected_buffs = None

    """
    The fight, hooks of Combat
    """

    def is_combat_ready(self):
        """
        Returns:
            bool: On the panel of a stage, or on the stage list a fight comes back to
        """
        return self.appear(ABYSS_START) or self.appear(ABYSS_STAGES_CHECK)

    def handle_combat_ready(self, interval=5):
        return self.appear_then_click(ABYSS_START, interval=interval)

    def combat_resource_get(self):
        # The pages of 日渡尘影 show 晦影星沙, a fight costs no stamina
        return None

    def is_combat_executing(self):
        """
        The HUD of a stage: the door left of its name (塑流圜影I 第1间) and the star goals under 挑战目标.
        No auto toggle on a stage never cleared, no damage row.
        """
        return self.appear(ABYSS_EXIT) and self.appear(ABYSS_GOAL)

    def is_combat_approach(self):
        return self.appear(ABYSS_APPROACH)

    def combat_exit_button(self):
        return ABYSS_EXIT

    def handle_combat_popup(self):
        # The buff of the stage when its fight begins, 点击任意处关闭
        if self.appear_then_click(ABYSS_BUFF_CLOSE, interval=2):
            return True
        # QUEST CLEARED between the two rooms of a stage of two teams: 一时离脱 / 再挑战 / 继续, the gold one on
        # the right goes on to the room of the second team (live on JP 12-11); the other two are never touched
        if self.appear(ABYSS_ROOM_CLEAR, interval=3):
            logger.info('Room cleared, on to the next room')
            self.device.click(ABYSS_ROOM_NEXT)
            self.interval_reset(ABYSS_ROOM_CLEAR, interval=3)
            return True
        # A team that is not full (a member without its kibo, a slot empty): the game asks once before it starts.
        # Only that question is confirmed, the dialog is told by its text
        if self.appear(POPUP_CONFIRM, interval=2):
            body = OCR_ABYSS_CONFIRM_BODY.ocr_single_line(self.device.image).replace(' ', '')
            if any(word in body for word in TEAM_NOT_FULL_WORDS):
                logger.info(f'The team is not full, start anyway: {body!r}')
                self.device.click(POPUP_CONFIRM)
                self.interval_reset(POPUP_CONFIRM, interval=2)
                return True
        if self._abyss_stage is not None:
            room_idx = self._abyss_room_index
            if 0 <= room_idx < len(self._abyss_stage.rooms) and self._abyss_stage.rooms[room_idx].buff_choices:
                if self.abyss_buff_choose(self._abyss_stage, room_index=room_idx, click=True) is not None:
                    return True
        return False

    def combat_progress_update(self, hud=True, read=True):
        # No damage row on this HUD, the timer of the stage ends a fight that does not progress.
        # On dual-team stages, a non-HUD gap (loading screen between 第1间 and 第2间) triggers a room check.
        if not hud:
            self._abyss_room_check_needed = True
            return 0.
        if (self._abyss_room_check_needed and self._abyss_stage is not None
                and self._abyss_stage.teams >= 2):
            self._abyss_room_check_needed = False
            room = self.abyss_room_index()
            if room is not None and room != self._abyss_room_index:
                self.abyss_on_room_change(room)
        return 0.

    def abyss_room_index(self):
        """
        Read 0-based room index from top-left fight HUD header (e.g. '恒溯圜影I 第2间' -> 1).
        """
        text = Ocr(OCR_ABYSS_ROOM, name='AbyssRoom').ocr_single_line(self.device.image)
        return parse_abyss_room_index(text)

    def abyss_on_room_change(self, room_index):
        """
        Handle transition from Room 1 (第1间) to Room 2 (第2间) in dual-team Abyss modes:
        updates ``combat_enemies`` for the new room and resets ``TeamLearner`` so Team 2 is
        identified cleanly without Team 1's cached members.
        """
        stage = self._abyss_stage
        prev = self._abyss_room_index
        self._abyss_room_index = room_index
        if stage is not None and 0 <= room_index < len(stage.rooms):
            self.combat_enemies = stage.rooms[room_index].enemy_elements
            logger.info(f'{stage.cn}: switched room {prev + 1} -> {room_index + 1}, '
                        f'enemy elements {self.combat_enemies}')
        if self.combat_manual:
            self.control_reset(keep_team=False)

    def combat_execute_end(self):
        # BATTLE RESULTS with TRIAL COMPLETED, the stars of the goals reached and 返回 / 下一关. The art of the member
        # on the field is behind the pale gold letters, only their shape is compared
        if self.match_white(ABYSS_RESULT_WON, threshold=200):
            return True
        # On the cloud stream the pale gold letters come washed out (ABYSS_RESULT_WON 0.72 live 12-18, stuck after
        # VII): its 返回 is on BATTLE RESULTS alone, the page of a lost stage has 退出挑战 / 重新挑战
        if self.appear(ABYSS_RESULT_BACK) and not self.appear(ABYSS_DEFEAT):
            return True
        # DUEL DEFEAT: the timer ran out or the team fell, 退出挑战 / 重新挑战
        if self.appear(ABYSS_DEFEAT) and self.appear(DEFEAT_EXIT):
            return False
        return super().combat_execute_end()

    # Game clock of the last stage won (TIME on BATTLE RESULTS), seconds
    abyss_result_time = None
    _abyss_result_reads = ()

    def handle_combat_result(self):
        """
        BATTLE RESULTS: its TIME read twice the same (it counts up while the page comes in), then 返回, a loading
        screen, the stage list.
        """
        if not self.appear(ABYSS_RESULT_BACK):
            return False
        if self.abyss_result_time is None and len(self._abyss_result_reads) < 8:
            seconds = parse_clock(Ocr(OCR_ABYSS_RESULT_TIME, name='AbyssResultTime').ocr_single_line(self.device.image))
            reads = self._abyss_result_reads
            if seconds is not None and reads and reads[-1] == seconds:
                self.abyss_result_time = seconds
                logger.attr('AbyssResultTime', f'{seconds // 60}:{seconds % 60:02d}')
            self._abyss_result_reads = reads + (seconds,)
            if self.abyss_result_time is None:
                return True
        return self.appear_then_click(ABYSS_RESULT_BACK, interval=3)

    # The stage lost last was left with 保存并退出. A stage of one room does not ask, it ends on the stage list
    abyss_progress_kept = False

    def combat_defeat_exit(self, skip_first_screenshot=True):
        """
        DUEL DEFEAT is left with 退出挑战, never 重新挑战: a loading screen, then the stage list.
        (The page of a lost kibo duel has the same title, page_duel_result, its 退出挑战 is elsewhere.)

        Pages:
            in: DUEL DEFEAT
            out: page_abyss_stages; with the progress kept, the question of the stage in progress over page_main
        """
        logger.hr('Abyss defeat exit', level=2)
        self.abyss_progress_kept = False
        in_main = Timer(2, count=3)
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=60):
            # End
            if self.appear(ABYSS_STAGES_CHECK) or self.appear(ABYSS_START):
                break
            if self.abyss_progress_kept:
                # 保存并退出 loads the world, not the stage list, and the game asks at once to go on with the stage
                # (every loss 12-19 to 12-23, the loop waited its 60 s under it). It is answered on the way to the
                # next page, handle_abyss_resume()
                if self.abyss_resume_question():
                    logger.info('Out of the stage, the game asks to go on with it')
                    break
                if not self.is_in_main():
                    in_main.clear()
                elif in_main.start().reached():
                    break
            if self.appear(ABYSS_DEFEAT) and self.appear_then_click(DEFEAT_EXIT, interval=3):
                continue
            # 退出挑战 asks whether to keep the progress of the stage (JP: 現在の進行度を保存しますか？, buttons
            # キャンセル / 保存して終了): leaving is what was asked, the right button, told by the question
            if self.appear(POPUP_CANCEL, interval=3):
                body = OCR_ABYSS_CONFIRM_BODY.ocr_single_line(self.device.image).replace(' ', '')
                if any(word in body for word in SAVE_PROGRESS_WORDS):  # cn-only: holds the JP words
                    logger.info(f'Leave the stage, keep its progress: {body!r}')
                    self.device.click(ABYSS_SAVE_EXIT)
                    self.interval_reset(POPUP_CANCEL, interval=3)
                    self.abyss_progress_kept = True

    def abyss_resume_question(self):
        """
        Returns:
            str: Text of the question to go on with the stage in progress, '' if it is not on screen. Its buttons are
                its own (放弃挑战 / 继续挑战), told by its text once the white panel of a dialog is on screen
        """
        panel = self.device.image[330:400, 330:950]
        if float(panel.mean()) < 175.:
            return ''
        body = OCR_ABYSS_CONFIRM_BODY.ocr_single_line(self.device.image).replace(' ', '')
        return body if any(word in body for word in RESUME_WORDS) else ''  # cn-only: holds the JP words

    def handle_abyss_resume(self):
        """
        The question on entering 日渡尘影 when a stage was left with its progress kept (JP: 進行中のチャレンジが
        あります。保存されている進行状況から再開しますか？ with 挑戦放棄 / 挑戦再開), and after leaving one that way.

        - The game keeps the progress of a lost stage too: the room lost, the time already used and the team. The same
          room with the same team in the time left was lost three days in a row (恒溯 VII, 12-19 to 12-22) and nothing
          else was tried. With `abyss_give_up` a stage that was lost (Abyss.Misses) is given up, the left button: it
          starts again at its first room, with the teams of today. Without it one lost today waits for tomorrow
        - Any other stage (a run cut off by the clock or a restart) goes on from its room, the right button
        - No try left today: the X, the progress stays

        Returns:
            bool: If clicked
        """
        body = self.abyss_resume_question()
        if not body:
            return False
        if self.get_interval_timer(ABYSS_SAVE_EXIT, interval=3).reached():
            self.interval_reset(ABYSS_SAVE_EXIT, interval=3)
            if self.abyss_tries_left() <= 0:
                # It comes again on every way in, the run of the day ends here
                logger.info('A stage is in progress and the next try is tomorrow, close the question')
                self.device.click(ABYSS_DIALOG_CLOSE)
                raise AbyssOverToday
            text = OCR_ABYSS_SAVED_STAGE.ocr_single_line(self.device.image)
            stage, room = parse_saved_stage(text, now=self._abyss_now)
            logger.attr('AbyssSaved', f'{stage.cn if stage else text!r} room {room + 1}')
            misses = misses_load(self.config.Abyss.Misses)
            lost = self.abyss_lost_today() if stage is None else stage.id in misses
            today = server_day(self._abyss_now)
            if lost and not self.abyss_give_up and (stage is None or misses[stage.id][2] == today):
                logger.info('The stage in progress was lost today, its room is tried again tomorrow')
                self.device.click(ABYSS_DIALOG_CLOSE)
                raise AbyssOverToday
            if lost and self.abyss_give_up:
                logger.info('The stage in progress was lost before, give its progress up and start it anew')
                self.device.click(ABYSS_GIVE_UP)
            else:
                logger.info(f'A stage is in progress, go on from it: {body!r}')
                self.device.click(ABYSS_SAVE_EXIT)
                # The game loads into the room saved, the task fights it before it reads the mode page
                self.abyss_resumed = True
                self._abyss_saved = (stage, room)
        return True

    # 放弃挑战 for a stage lost before. Off until the click was seen live (12-22): what follows it is not known,
    # the game has a second question 是否要放弃当前挑战 in its texts. Off, the stage goes on from its room as before,
    # once a day while it is lost
    abyss_give_up = False
    abyss_resumed = False
    # (AbyssStage | None, room from 0) of the progress resumed
    _abyss_saved = (None, 0)

    def abyss_lost_today(self):
        """
        Returns:
            bool: If a stage was lost today
        """
        self.config.AbyssLossesToday.update()
        return self.config.AbyssLossesToday.Value > 0

    def abyss_tries_left(self):
        """
        Returns:
            int: Fights without a gain (a loss, or a win without a new star) still to be had today, Abyss.DailyTries
        """
        self.config.AbyssLossesToday.update()
        self.config.AbyssRetriesToday.update()
        return self.config.Abyss.DailyTries - self.config.AbyssLossesToday.Value - self.config.AbyssRetriesToday.Value

    def abyss_stage_record(self, stage, gained, lost=False):
        """
        Remember a stage that gained nothing in a row, forget it once it gained a star

        Args:
            stage (AbyssStage):
            gained (bool): If the fight gave the stage a new star
            lost (bool): If the fight was lost
        """
        if lost:
            self.config.AbyssLossesToday.add(1)
        misses = misses_load(self.config.Abyss.Misses)
        if gained:
            if misses.pop(stage.id, None) is not None:
                self.config.Abyss.Misses = misses_dump(misses)
            return
        times = misses.get(stage.id, (0, 0, ''))[0] + 1
        misses[stage.id] = (times, self.config.GrowTeamLevel.Value, server_day())
        self.config.Abyss.Misses = misses_dump(misses)
        if lost:
            logger.warning(f'Lost {stage.cn} (Lv.{stage.level}), {times} times in a row without a gain, '
                           f'its next try is tomorrow')
        else:
            self.config.AbyssRetriesToday.add(1)
            logger.info(f'{stage.cn} won again without a new star, {times} times in a row')

    def abyss_resume_fight(self):
        """
        The room of a stage resumed: wait for it to load, then fight it to its end.

        Pages:
            in: the loading after 挑戦再開
            out: page_abyss_stages
        """
        self.abyss_resumed = False
        self._abyss_stage, self._abyss_room_index = self._abyss_saved
        self._abyss_room_check_needed = False
        if self._abyss_stage is not None and self._abyss_room_index < len(self._abyss_stage.rooms):
            self.combat_enemies = self._abyss_stage.rooms[self._abyss_room_index].enemy_elements
        logger.hr('Abyss resumed stage', level=1)
        for _ in self.loop(timeout=90):
            if self.is_combat_executing() or self.appear(ABYSS_BUFF_CLOSE) or self.appear(ABYSS_ROOM_CLEAR):
                break
            if self.handle_combat_popup():
                continue
        return self.combat_leftover(skip_first_screenshot=True)

    def ui_additional(self):
        if self.handle_abyss_resume():
            return True
        # 挑战再开 loads straight into the room saved, page_abyss never shows on the way: the room is fought to its end
        # here, then the way to page_abyss goes on from the stage list (12-21: production stuck on it every 9 min)
        if self.abyss_resumed and self.is_combat_executing():
            self.abyss_resume_fight()
            return True
        return super().ui_additional()

    def combat_leftover(self, skip_first_screenshot=True):
        """
        A fight of 日渡尘影 left on screen when the task starts: one still running is fought to its end, a result
        page is left to the stage list. Commission pages are Combat's.

        Returns:
            bool: If a combat page was handled
        """
        if not skip_first_screenshot or not self.device.has_cached_screenshot():
            self.device.screenshot()
        end = self.combat_execute_end()
        if end is None and not self.is_combat_executing() and not self.appear(ABYSS_BUFF_CLOSE):
            return super().combat_leftover(skip_first_screenshot=True)
        logger.hr('Abyss leftover', level=1)
        if end is None:
            end = self.combat_execute() is True
        if end:
            self.combat_finish()
        else:
            # A fight lost counts like any other of the day, and its stage is known when it was resumed
            self.combat_defeat_exit()
            if self._abyss_stage is not None:
                self.abyss_stage_record(self._abyss_stage, gained=False, lost=True)
            else:
                self.config.AbyssLossesToday.add(1)
                logger.warning('A stage left on screen was lost')
        return True

    def abyss_end_outdoors(self):
        """
        The task ends where the big map opens, for the World tasks after it: a fight of 日渡尘影 brings the character
        back where it was, a run started indoors (where the story stops) ends indoors. World.world_leave_indoors()
        takes it out through the homestead and a teleport.

        Returns:
            bool: If the character was moved out

        Pages:
            in: any
            out: page_main, where the big map opens
        """
        from tasks.map.world.world import World
        # Out of the abyss with this class, its popups are known here (the question of a stage in progress)
        try:
            self.ui_goto_main()
        except AbyssOverToday:
            # The question stood there still, it is closed now
            self.ui_goto_main()
        world = World(config=self.config, device=self.device)
        world.device.screenshot()
        if not world.is_indoors():
            return False
        logger.info('Indoors after 日渡尘影, the big map does not open here: out')
        return world.world_leave_indoors()

    def abyss_fight(self):
        """
        Fight the stage of the panel, by hand.

        Returns:
            bool: If won

        Pages:
            in: page_abyss_prepare, the team set
            out: page_abyss_stages
        """
        logger.hr('Abyss fight', level=2)
        self.abyss_result_time = None
        self._abyss_result_reads = ()
        self._abyss_room_index = 0
        self._abyss_room_check_needed = False
        if self._abyss_stage is not None and self._abyss_stage.rooms:
            self.combat_enemies = self._abyss_stage.rooms[0].enemy_elements
        self.combat_cost = 0
        self.combat_limit = 1
        self.combat_reserve = 0
        self.combat_claim = False
        self.combat_done = 0
        self.combat_claimed = 0
        self.combat_resource = None
        self.combat_defeated = False
        if not self.combat_prepare():
            return False
        # 'cleared', a chest not reached: the stage was left like a lost one, no result page comes
        if self.combat_execute() is not True:
            self.combat_defeated = True
            self.combat_defeat_exit()
            return False
        self.combat_finish()
        return True

    """
    Pages
    """

    def abyss_mode_label(self, mode):
        """
        Returns:
            BoxedResult | None: The label of the mode on the mode page

        Pages:
            in: page_abyss
        """
        for result in Ocr(OCR_ABYSS_MODES, name='AbyssModes').detect_and_ocr(self.device.image):
            if mode_text(result.ocr_text, mode) is not None:
                return result
        return None

    def is_abyss_mode_locked(self):
        """
        Returns:
            bool: If the toast of a locked mode shows, 需要通关上一难度才能解锁

        Pages:
            in: page_abyss
        """
        toast = Ocr(OCR_ABYSS_TOAST, name='AbyssToast').ocr_single_line(self.device.image)
        locked = AbyssText.find(944379185)
        toast = toast.replace(' ', '')
        return any(name and name in toast for name in (locked.cn, locked.jp))

    def abyss_mode_enter(self, mode, skip_first_screenshot=True):
        """
        Args:
            mode (AbyssMode):

        Returns:
            bool: If the stage list of the mode shows, False if the mode is locked (its toast read) or not entered

        Pages:
            in: page_abyss, or the stage list of any mode
            out: page_abyss_stages of the mode
        """
        logger.hr(f'Abyss mode {mode.cn}', level=2)
        click_timer = Timer(3, count=3)
        # Center of the mode's label on the last read, it is clicked once two reads agree
        last = None
        clicked = False
        clicks = 0
        misses = 0
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=40):
            if self.appear(ABYSS_STAGES_CHECK):
                title = Ocr(OCR_ABYSS_TITLE, name='AbyssTitle').ocr_single_line(self.device.image)
                if mode_text(title, mode) is not None:
                    logger.info(f'Abyss mode {mode.cn} entered')
                    return True
                self.appear_then_click(MENU_BACK, interval=3)
                continue
            if self.ui_page_appear(page_abyss):
                # A locked mode only toasts above the ring
                if clicked and self.is_abyss_mode_locked():
                    logger.info(f'Abyss mode {mode.cn} is locked')
                    return False
                if not click_timer.reached():
                    continue
                label = self.abyss_mode_label(mode)
                if label is None:
                    # The labels come after the ring of the page has turned in
                    last = None
                    misses += 1
                    if misses > 1:
                        logger.warning(f'Abyss mode {mode.cn} not on the mode page')
                    click_timer.reset()
                    continue
                x1, y1, x2, y2 = label.box
                center = ((x1 + x2) // 2, (y1 + y2) // 2)
                if last is not None and abs(center[0] - last[0]) <= LABEL_STILL \
                        and abs(center[1] - last[1]) <= LABEL_STILL:
                    if clicks % 2:
                        # A tap that only brought the mode forward (its big title and gold numeral, live 12-18:
                        # five taps on the title of 恒溯 opened nothing): its tablet over the title opens it
                        x, y = x1 + MODE_TABLET[0], y1 + MODE_TABLET[1]
                        self.device.click(ClickButton((x - 15, y - 15, x + 15, y + 15), name=f'ABYSS_TABLET_{mode.id}'))
                    else:
                        self.device.click(label.button)
                    clicks += 1
                    click_timer.reset()
                    clicked = True
                    last = None
                else:
                    # Read again before the click, the ring may be turning
                    last = center
                continue
        logger.warning(f'Abyss mode {mode.cn} not entered')
        return False

    def abyss_stars(self):
        """
        Returns:
            int | None: Stars of the mode, from its stage list

        Pages:
            in: page_abyss_stages
        """
        current, _, total = DigitCounter(OCR_ABYSS_STARS, name='AbyssStars').ocr_single_line(self.device.image)
        expected = self._abyss_expected_stars or 21
        if total != expected or current > total:
            return None
        return current

    def abyss_card_origins(self, labels):
        """
        Where the first card of the list would be, from the labels whose numeral is read right.
        CN: IV to VII are read right, I II III come back as one another. JP: the text reads Ⅱ and Ⅲ right but
        Ⅳ Ⅵ Ⅶ come back as V, Ⅱ or Ⅴ, so the numeral is read from the big white one drawn over the top of
        the card instead, which is the same on both servers.

        Args:
            labels (list[tuple[BoxedResult, int | None]]): The label and the numeral read from it

        Returns:
            list[int]: One origin per label that places the cards
        """
        if game_lang() == 'jp':
            origins = []
            for result, _ in labels:
                index = card_numeral_glyph(self.device.image, result.box)
                if index is not None:
                    origins.append(result.box[0] - (index - 1) * CARD_SPACING)
            return origins
        return [result.box[0] - (index - 1) * CARD_SPACING for result, index in labels
                if index is not None and index >= 4]

    def abyss_cards(self, mode):
        """
        The cards of the stage list on this screenshot. Numerals with a V (IV-VII) are read right, I II and III come
        back as one another (II as I, III as IⅢ): the cards are placed from the labels with a V, 250 px apart.

        Args:
            mode (AbyssMode):

        Returns:
            dict[int, AbyssCard]: Cards by index, empty if no label with a V was read

        Pages:
            in: page_abyss_stages
        """
        labels = []
        for result in Ocr(OCR_ABYSS_CARDS, name='AbyssCards').detect_and_ocr(self.device.image):
            if mode_text(result.ocr_text, mode) is not None:
                labels.append((result, card_numeral(result.ocr_text, mode)))
        origins = self.abyss_card_origins(labels)
        if not origins:
            logger.warning('No card label to place the cards by')
            return {}
        origins.sort()
        origin = origins[len(origins) // 2]
        # A numeral misread by one (JP glyphs at the edge of the list: -881, -383, -383, -380, -136 live 12-19)
        # places one card a spacing off: the labels that agree with the median place the cards, if they are most
        agree = [o for o in origins if abs(o - origin) <= CARD_SPACING // 4]
        if len(agree) * 2 <= len(origins) or (len(origins) > 1 and len(agree) < 2):
            logger.warning(f'Card labels do not agree: {origins}')
            return {}
        origin = agree[len(agree) // 2]
        width = self.device.image.shape[1]
        cards = {}
        for result, _ in labels:
            index = round((result.box[0] - origin) / CARD_SPACING) + 1
            if not 1 <= index <= 7:
                continue
            x, y = result.box[:2]
            lock = (x + CARD_LOCK[0], y + CARD_LOCK[1], x + CARD_LOCK[2], y + CARD_LOCK[3])
            locked = bool(self.match_multi(ABYSS_STAGE_LOCK, search=lock)) if lock[2] <= width else None
            cards[index] = AbyssCard(index=index, label=result.box, locked=locked,
                                     stars=self.abyss_card_stars(result.box), box=self.abyss_card_box(result.box))
        logger.attr('AbyssCards', {ROMAN[i]: ('locked' if c.locked else ('?' if c.locked is None else 'open'))
                                   + f' stars={c.stars}' + (' box' if c.box else '')
                                   for i, c in sorted(cards.items())})
        return cards

    def abyss_cards_stable(self, mode, skip_first_screenshot=True):
        """
        The cards once two reads in a row agree. The list scrolls by itself to the newest stage when it opens, and
        a claim leaves sparks over the cards: one read of a card with two stars counted three (live 12-04).

        Returns:
            dict[int, AbyssCard]: Empty if the reads never agreed

        Pages:
            in: page_abyss_stages
        """
        prev = None
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=10):
            if not self.appear(ABYSS_STAGES_CHECK):
                prev = None
                continue
            cards = self.abyss_cards(mode)
            state = {i: c.state() for i, c in cards.items()}
            if cards and state == prev:
                return cards
            prev = state
        logger.warning('Stage cards not stable')
        return {}

    def abyss_card_stars(self, label):
        """
        The three stars over a card label, found where they are: the OCR box of the label moves by a few pixels
        from read to read (with or without the dot of its pill), stars at fixed offsets from it took the gold of
        the second star for the third (live 12-04). Each star is a run of columns with gold or dark gray pixels, the
        stars are 2-5 empty columns apart; a star is earned when it has more gold than dark gray.

        Args:
            label (tuple): OCR box of the card label

        Returns:
            int | None: Stars earned, None if three stars are not found (off screen, covered)
        """
        x, y = label[:2]
        x1, y1, x2, y2 = x + CARD_STAR_BAND[0], y + CARD_STAR_BAND[1], x + CARD_STAR_BAND[2], y + CARD_STAR_BAND[3]
        # A card at the edge of the screen: three stars must still be found in what shows
        x1, x2 = max(x1, 0), min(x2, self.device.image.shape[1])
        crop = self.device.image[y1:y2, x1:x2]
        hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)
        gold = ((hsv[..., 0] >= 12) & (hsv[..., 0] <= 35) & (hsv[..., 1] >= GOLD_SATURATION)
                & (hsv[..., 2] >= GOLD_VALUE))
        dark = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY) <= 80
        # A column of a star has two of its pixels at least, a stray one is no star
        columns = (gold | dark).sum(axis=0) >= 2
        runs = []
        start = None
        gap = 0
        for i, filled in enumerate(columns.tolist() + [False] * (STAR_GAP + 1)):
            if filled:
                if start is None:
                    start = i
                gap = 0
                end = i
            elif start is not None:
                gap += 1
                if gap > STAR_GAP:
                    runs.append((start, end + 1))
                    start = None
        runs = [(a, b) for a, b in runs if b - a >= STAR_WIDTH]
        if len(runs) != 3:
            return None
        return sum(1 for a, b in runs if gold[:, a:b].sum() > dark[:, a:b].sum())

    def abyss_card_box(self, label):
        """
        Returns:
            bool: If the first-clear box of the card is ready to claim
        """
        x, y = label[0] + CARD_BOX[0], label[1] + CARD_BOX[1]
        if x + 18 > self.device.image.shape[1]:
            return False
        area = (x - 18, y - 18, x + 18, y + 18)
        return gold_pixels(self.device.image, area, GOLD_SATURATION, GOLD_VALUE) >= BOX_PIXELS

    def abyss_cards_all(self, mode, skip_first_screenshot=True):
        """
        All seven cards: the list is read where it stands (it opens scrolled to the newest stage), then dragged to
        its start and to its end.

        Returns:
            dict[int, AbyssCard]:

        Pages:
            in: page_abyss_stages
        """
        cards = {}

        def merge(read):
            # A card at the edge of the screen has its lock or stars cut, the read of a later view has them
            for index, card in read.items():
                if index not in cards or cards[index].locked is None or cards[index].stars is None:
                    cards[index] = card

        merge(self.abyss_cards_stable(mode, skip_first_screenshot=skip_first_screenshot))
        for forward, end in [(False, 1), (True, 7)]:
            for _ in range(4):
                if end in cards and cards[end].locked is not None and cards[end].stars is not None:
                    break
                ABYSS_CARD_LIST.drag(self, forward=forward)
                merge(self.abyss_cards_stable(mode))
        logger.attr('AbyssStageStars', {ROMAN[i]: c.stars for i, c in sorted(cards.items())})
        return cards

    def abyss_stage_opened(self, mode):
        """
        The stage of the panel on screen, told by the level of its boss: the stages of a mode have levels of
        their own (塑流 Lv.40-70, 恒溯 Lv.60-80, 汐变 Lv.70-90). OCR drops the numeral of the title
        (塑流圜影I read 塑流圜影, live 12-04).

        Returns:
            int | None: 1 to 7, None if not readable

        Pages:
            in: page_abyss_prepare
        """
        stages = abyss_mode_stages(mode, now=self._abyss_now)
        if not stages:
            return None
        areas = [OCR_ABYSS_BOSS_LEVEL]
        if mode.teams >= 2:
            areas.extend(OCR_ABYSS_BOSS_LEVEL_DUAL)
        for area in areas:
            level = Digit(area, name='AbyssBossLevel').ocr_single_line(self.device.image)
            for stage in stages:
                if stage.level == level:
                    return stage.index
        # Fallback: parse numeral from stage preparation title if OCR read it cleanly
        title = Ocr(OCR_ABYSS_PREPARE_TITLE, name='AbyssPrepareTitle').ocr_single_line(self.device.image)
        numeral = card_numeral(title, mode)
        if numeral is not None and any(s.index == numeral for s in stages):
            return numeral
        return None

    def abyss_stage_open(self, mode, index, skip_first_screenshot=True):
        """
        Args:
            mode (AbyssMode):
            index (int): 1 to 7

        Returns:
            bool: If the panel of the stage shows

        Pages:
            in: page_abyss_stages
            out: page_abyss_prepare
        """
        logger.hr(f'Abyss stage {mode.cn}{ROMAN[index]}', level=2)
        stages = {s.index: s for s in abyss_mode_stages(mode, now=self._abyss_now)}
        target_stage = stages.get(index)
        click_timer = Timer(3, count=3)
        drags = 0
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=60):
            if self.appear(ABYSS_START):
                opened = self.abyss_stage_opened(mode)
                if opened == index:
                    # The fight by hand picks the damage dealer against the room's boss
                    if target_stage is not None and target_stage.rooms:
                        self._abyss_stage = target_stage
                        self._abyss_room_index = 0
                        self.combat_enemies = target_stage.rooms[0].enemy_elements
                    return True
                if opened is not None:
                    logger.warning(f'Opened {ROMAN[opened]} instead of {ROMAN[index]}, back')
                    self.appear_then_click(MENU_BACK, interval=3)
                continue
            if self.appear(ABYSS_STAGES_CHECK):
                if not click_timer.reached():
                    continue
                cards = self.abyss_cards(mode)
                if index in cards:
                    self.device.click(cards[index].button)
                    click_timer.reset()
                    continue
                if cards and drags < 4:
                    ABYSS_CARD_LIST.drag(self, forward=index > max(cards))
                    drags += 1
                    continue
        logger.warning(f'Abyss stage {mode.cn}{ROMAN[index]} not opened')
        return False

    def abyss_team_slots_area(self, team_index=1, teams=1):
        """
        Return the member-slot search area for ``team_index`` (1-based) on ``page_abyss_prepare``.
        """
        if teams <= 1:
            return TEAM_SLOTS
        idx = max(0, min(team_index - 1, len(TEAM_SLOTS_DUAL) - 1))
        return TEAM_SLOTS_DUAL[idx]

    def abyss_team_empty_count(self, team_index=1, teams=1):
        """
        Count empty member silhouettes (0..3) in the given team's slot area.
        """
        search = self.abyss_team_slots_area(team_index=team_index, teams=teams)
        return len(self.match_multi(ABYSS_TEAM_EMPTY, search=search))

    def abyss_team_select(self, team_index, teams=2, skip_first_screenshot=True):
        """
        Focus Team 1 or Team 2 on a dual-team stage panel before opening 预设编队: a preset goes to the row that was
        touched last, and the row is touched by tapping its first member slot (live on JP 12-11: the tap opens the
        panel of characters on the left, the 预设编队 button and the start button stay where they are).

        Args:
            team_index (int): 1 or 2
            teams (int): Number of teams on the stage (2 for 恒溯圜影 / 汐变圜影)

        Returns:
            bool: True if a team focus click was sent (or single-team no-op)
        """
        if teams <= 1:
            return True
        if not skip_first_screenshot:
            self.device.screenshot()
        idx = max(0, min(team_index - 1, len(TEAM_TABS) - 1))
        button = TEAM_TABS[idx]
        logger.info(f'Select dual-team row {team_index} via {button.name}')
        self.device.click(button)
        return True

    def abyss_team_fill(self, preset, skip_first_screenshot=True, team_index=1, teams=1, force=False):
        """
        A stage has a team of its own, empty until a player sets it, then kept for the next stages. An empty one is
        filled from a preset of the player (预设编队): no preset, member, kibo or gear is edited, and a team set
        on the stage is kept as it is.

        Args:
            preset (int): 1 to 4, the row of 预设编队
            team_index (int): 1 for single-team or Half 1; 2 for Half 2 in dual-team modes
            teams (int): Number of teams required by the stage (1 or 2)
            force (bool): Apply the preset to a team that has members too

        Returns:
            bool: If the team slot has a team

        Pages:
            in: page_abyss_prepare
            out: page_abyss_prepare
        """
        if not skip_first_screenshot:
            self.device.screenshot()
        empty = self.abyss_team_empty_count(team_index=team_index, teams=teams)
        if empty < 3 and not force:
            logger.info(f'The stage team {team_index} has its team ({3 - empty} of 3 members)')
            return True
        if teams >= 2:
            self.abyss_team_select(team_index=team_index, teams=teams, skip_first_screenshot=True)
        logger.hr(f'Abyss team {team_index} from preset {preset:02d}', level=2)
        applied = False
        click_timer = Timer(2, count=3)
        for _ in self.loop(timeout=30):
            if self.appear(ABYSS_PRESET_CHECK):
                if applied:
                    # The list stays open after the check mark, the return arrow closes it
                    self.appear_then_click(MENU_BACK, interval=3)
                    continue
                if not click_timer.reached():
                    continue
                for result in Ocr(OCR_ABYSS_PRESETS, name='AbyssPresets').detect_and_ocr(self.device.image):
                    # '01 /DETAIL': the number of the row, then a small caption
                    number = re.match(r'0(\d)', result.ocr_text.replace(' ', ''))
                    if number and int(number.group(1)) == preset:
                        x, y = result.box[0] + PRESET_APPLY[0], result.box[1] + PRESET_APPLY[1]
                        self.device.click(ClickButton((x - 12, y - 12, x + 12, y + 12), name=f'ABYSS_PRESET_{preset}'))
                        logger.info(f'Apply preset {preset:02d} to empty team {team_index} of the stage')
                        applied = True
                        click_timer.reset()
                        break
                else:
                    logger.warning(f'Preset {preset:02d} not in the list')
                    click_timer.reset()
                continue
            if self.appear(ABYSS_START):
                empty = self.abyss_team_empty_count(team_index=team_index, teams=teams)
                if empty < 3 and (applied or not force):
                    logger.info(f'Team {team_index} filled from preset {preset:02d} ({3 - empty} of 3 members)')
                    return True
                if applied:
                    logger.error(f'Preset {preset:02d} is empty, set a team in it or choose another one')
                    return False
                self.appear_then_click(ABYSS_PRESET, interval=3)
                continue
        logger.warning(f'Team {team_index} of the stage was not set')
        return False

    def _abyss_call_team_fill(self, preset, team_index=1, teams=1, skip_first_screenshot=True):
        """
        Invoke ``self.abyss_team_fill`` while remaining 100% compatible with subclasses/stubs that
        override the legacy 2-argument ``abyss_team_fill(self, preset, skip_first_screenshot=True)``.
        """
        sig = inspect.signature(self.abyss_team_fill)
        if 'team_index' in sig.parameters and 'teams' in sig.parameters:
            return self.abyss_team_fill(
                preset=preset,
                skip_first_screenshot=skip_first_screenshot,
                team_index=team_index,
                teams=teams,
            )
        if teams >= 2 and team_index > 1:
            self.abyss_team_select(team_index=team_index, teams=teams, skip_first_screenshot=skip_first_screenshot)
        return self.abyss_team_fill(preset=preset, skip_first_screenshot=skip_first_screenshot)

    def abyss_teams_fill(self, stage, preset=None, second_preset=None, skip_first_screenshot=True):
        """
        Fill all required teams of ``stage`` without ever overwriting a non-empty user-customized team:
          - Single-team (塑流圜影): Team 1 from ``Abyss.Preset``
          - Dual-team (恒溯圜影 / 汐变圜影): Team 1 from ``Abyss.Preset``, then switch to Team 2 tab
            and fill Team 2 from ``Abyss.SecondPreset`` if empty.
        """
        first = self.config.Abyss.Preset if preset is None else preset
        second = self.config.Abyss.SecondPreset if second_preset is None else second_preset
        if stage.teams <= 1:
            main = self.abyss_main_preset() if preset is None else 0
            if main and self._abyss_main_applied != main:
                # The team of a stage stays what it was when it was first set, 12-19: 塑流 VII with 涂山小玉 · 末音 ·
                # 星临者 in 3:05 while the active squad was ten levels stronger
                if not self.abyss_team_fill(preset=main, skip_first_screenshot=skip_first_screenshot, force=True):
                    return False
                self._abyss_main_applied = main
                return True
            return self.abyss_team_fill(preset=main or first, skip_first_screenshot=skip_first_screenshot)
        if self.config.Abyss.Teams == 'auto' and preset is None and second_preset is None:
            if self.abyss_pair is not None:
                return self.abyss_teams_fill_auto(stage, skip_first_screenshot=skip_first_screenshot)
            # No plan of TeamSet (编队配置 never ran, or no two teams without a common member): as Teams=preset
            logger.info(f'{stage.cn}: no two teams planned, the teams of the stage or presets {first:02d} / '
                        f'{second:02d}')

        if first == second:
            logger.warning(f'{stage.cn}: Abyss.Preset ({first}) == Abyss.SecondPreset ({second}); '
                           f'dual-team Abyss requires distinct teams')

        presets = [first, second]
        for team_idx in range(1, stage.teams + 1):
            team_preset = presets[min(team_idx - 1, len(presets) - 1)]
            ok = self._abyss_call_team_fill(
                preset=team_preset,
                team_index=team_idx,
                teams=stage.teams,
                skip_first_screenshot=(skip_first_screenshot if team_idx == 1 else False),
            )
            if not ok:
                logger.warning(f'{stage.cn}: failed to prepare team {team_idx} (preset {team_preset:02d})')
                return False
        return True

    # The preset put on the stages of one team in this run, 0 before
    _abyss_main_applied = 0

    def abyss_main_preset(self):
        """
        The main team for the stages of one team with Teams=auto: the first of the two teams, the active squad.

        Returns:
            int: 1 to 4, 0 if TeamSet planned no two teams on this config yet
        """
        if self.config.Abyss.Teams != 'auto':
            return 0
        if self.abyss_pair is not None:
            return self.abyss_pair[0]
        from tasks.tool.team import abyss_first_preset
        return abyss_first_preset(self.config.config_name)

    # (first preset, second preset) of the two teams TeamSet planned for this run, None before
    abyss_pair = None
    # Members of the two planned teams, in the order of abyss_pair
    abyss_pair_names = ((), ())
    # The order of abyss_pair put on the stages in this run: (preset of room 1, preset of room 2), None before
    abyss_pair_applied = None

    def abyss_pair_order(self, stage):
        """
        Which planned team takes which room: the one with more members of the elements the room recommends goes in
        (abbys rooms' recommended elements). Live 12-18 with the squad of 源千代 in room 1 and 涂山小玉 · 末音 · 莉莉
        (two wind) in room 2: 恒溯 II (room 2 recommends thunder, 末音) 3 stars in 2:18, I / III / V (room 1
        recommends wind) 2 / 1 / 1 stars.

        Returns:
            tuple[int, int]: Presets of room 1 and room 2
        """
        from tasks.combat.keywords import CharacterKit
        first, second = self.abyss_pair

        def fits(names, room):
            kits = [CharacterKit.find_or_none(name) for name in names]
            return sum(1 for kit in kits if kit is not None and kit.element in room.elements)

        rooms = stage.rooms[:2]
        if len(rooms) < 2:
            return first, second
        names1, names2 = self.abyss_pair_names
        keep = fits(names1, rooms[0]) + fits(names2, rooms[1])
        swap = fits(names2, rooms[0]) + fits(names1, rooms[1])
        current = self.abyss_pair_applied or (first, second)
        if swap > keep:
            order = second, first
        elif keep > swap:
            order = first, second
        else:
            order = current
        miss = misses_load(self.config.Abyss.Misses).get(stage.id)
        if miss is not None and miss[0] % 2:
            # Lost or no star gained with that order the last time: both rooms share one clock, and which room needs
            # the stronger team is not in the data. The other order is the next thing to try
            logger.info(f'{stage.cn} gained nothing with that order last time, the teams change rooms')
            order = order[1], order[0]
        return order

    def abyss_teams_fill_auto(self, stage, skip_first_screenshot=True):
        """
        The two teams of a stage of two teams, from the presets TeamSet planned (TeamSet.team_two: the active squad
        and the combat preset with nobody in common), each in the room whose recommended elements it has. The first
        stage of a run sets both (the squads grow and change, a team carried over from another stage may share
        members with the planned one); later stages keep what they carry while the order of the rooms stays the
        same and no team is empty.

        Returns:
            bool: If both teams have members

        Pages:
            in: page_abyss_prepare
            out: page_abyss_prepare
        """
        if not skip_first_screenshot:
            self.device.screenshot()
        empty = [self.abyss_team_empty_count(team_index=i, teams=stage.teams) for i in (1, 2)]
        logger.attr('AbyssTeamsEmpty', empty)
        order = self.abyss_pair_order(stage)
        logger.attr('AbyssRooms', f'room 1 preset {order[0]:02d}, room 2 preset {order[1]:02d}')
        if max(empty) < 3 and self.abyss_pair_applied == order:
            logger.info(f'{stage.cn}: both teams set, kept')
            return True
        for team_index, preset in enumerate(order, start=1):
            if not self.abyss_team_fill(preset=preset, team_index=team_index, teams=stage.teams, force=True):
                return False
        self.abyss_pair_applied = order
        return True

    def abyss_pair_wanted(self):
        """
        Teams=auto plans the two teams only on an account where TeamSet planned the squads: the plan sets the combat
        preset, a squad of the player's own until 编队配置 runs (or while it only previews). Without it the stages of
        two teams go as with Teams=preset.

        Returns:
            bool: If the two teams are planned on 编队
        """
        from tasks.tool.team import team_planned
        if team_planned(self.config.config_name) and not self.config.cross_get('TeamSet', 'TeamSet', 'DryRun', False):
            return True
        logger.info('TeamSet has not planned the squads, two teams from the stages or Abyss.Preset / '
                    'Abyss.SecondPreset')
        return False

    def abyss_pair_plan(self):
        """
        Plan the two teams once a run, on 编队 (TeamSet.team_two).

        Returns:
            bool: If two presets were planned

        Pages:
            in: any
            out: page_team, or page_main if the squads were not read
        """
        from tasks.tool.team import TeamSet
        pair = TeamSet(config=self.config, device=self.device).team_two(end_main=False)
        if pair is None:
            return False
        first, second, names1, names2 = pair
        logger.info(f'Two teams: preset {first:02d} {" · ".join(names1)}, preset {second:02d} {" · ".join(names2)}')
        self.abyss_pair = (first, second)
        self.abyss_pair_names = (tuple(names1), tuple(names2))
        return True

    def abyss_buff_choose(self, stage, room_index=0, team_elements=(), click=False):
        """
        Hook for Mode 3 (汐变圜影) rooms with selectable ``buff_choices`` (abbys_buff_group).
        Picks the best buff via ``abyss_pick_buff`` and, when ``click=True`` and the buff card
        text is visible in ``OCR_ABYSS_BUFF_CHOICE``, clicks it and confirms.

        Returns:
            AbyssBuff | None: Selected buff, or None if the room has no buff choices (or click=True did not find UI)
        """
        buff = abyss_pick_buff(stage, room_index=room_index, team_elements=team_elements)
        if buff is None:
            return None
        if self._abyss_selected_buffs is None:
            self._abyss_selected_buffs = {}
        self._abyss_selected_buffs[(stage.id, room_index)] = buff.id
        if not click:
            logger.info(f'{stage.cn} room {room_index + 1} buff choice planned: {buff.cn} ({buff.id})')
            return buff
        for result in Ocr(OCR_ABYSS_BUFF_CHOICE, name='AbyssBuffChoice').detect_and_ocr(self.device.image):
            if any(name and name in result.ocr_text.replace(' ', '') for name in (buff.cn, buff.jp)):
                logger.info(f'{stage.cn} room {room_index + 1}: select buff {buff.cn}')
                self.device.click(result.button)
                self.device.click(ABYSS_BUFF_CONFIRM)
                return buff
        return None

    def abyss_boxes_claim(self, mode, skip_first_screenshot=True):
        """
        Claim the first-clear boxes of the cards on screen (5000 尤尼 or 2 items, 40 晦影星沙 each).

        Returns:
            int: Boxes claimed

        Pages:
            in: page_abyss_stages
            out: page_abyss_stages
        """
        claimed = 0
        for _ in range(7):
            if self.handle_reward_wait():
                continue
            cards = self.abyss_cards_stable(mode, skip_first_screenshot=skip_first_screenshot)
            skip_first_screenshot = True
            ready = [card for card in cards.values() if card.box]
            if not ready:
                break
            logger.info(f'Claim the first-clear box of {mode.cn}{ROMAN[ready[0].index]}')
            self.device.click(ready[0].box_button)
            claimed += 1
            self.handle_reward_wait()
        logger.attr('AbyssBoxes', claimed)
        return claimed

    def handle_reward_wait(self, skip_first_screenshot=True):
        """
        Close the 获得 popup of a claim, it comes after an animation

        Returns:
            bool: If closed one
        """
        closed = False
        appear = Timer(2, count=4).start()
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=10):
            if self.handle_reward():
                closed = True
                appear.reset()
                continue
            if self.appear(ABYSS_STAGES_CHECK) or self.appear(ABYSS_REWARDS_CHECK):
                if appear.reached():
                    break
        return closed

    def abyss_rewards_ready(self):
        """
        Returns:
            bool: If the red badge of 奖励馈赠 says a milestone is ready

        Pages:
            in: page_abyss_stages
        """
        return red_pixels(self.device.image, REWARDS_BADGE) >= 40

    def abyss_rewards_claim(self, skip_first_screenshot=True):
        """
        Claim the star milestones of the mode (奖励馈赠) the stars reached, when its badge says one is ready.
        A claimed row goes to the end of the list, the next one comes first.

        Returns:
            int: Milestones claimed

        Pages:
            in: page_abyss_stages
            out: page_abyss_stages
        """
        if not skip_first_screenshot:
            self.device.screenshot()
        if not self.abyss_rewards_ready():
            logger.info('No star milestone ready')
            return 0
        logger.hr('Abyss rewards', level=2)
        claimed = 0
        click_timer = Timer(2, count=3)
        empty = Timer(2, count=3)
        for _ in self.loop(timeout=60):
            if self.handle_reward():
                click_timer.reset()
                empty.clear()
                continue
            if self.appear(ABYSS_REWARDS_CHECK):
                if not click_timer.reached():
                    continue
                for result in Ocr(OCR_ABYSS_REWARD_STATES, name='AbyssRewardStates').detect_and_ocr(self.device.image):
                    if result.ocr_text.replace(' ', '') == '领取':
                        self.device.click(result.button)
                        claimed += 1
                        click_timer.reset()
                        empty.clear()
                        break
                else:
                    empty.start()
                    if empty.reached():
                        break
                continue
            if self.appear(ABYSS_STAGES_CHECK):
                if claimed:
                    break
                self.appear_then_click(ABYSS_STAGES_CHECK, interval=3)
                continue
        logger.attr('AbyssRewards', claimed)
        self.ui_ensure(page_abyss_stages)
        return claimed


class Abyss(AbyssUI):
    """
    日渡尘影, supporting all three modes from abbys_mode / abbys_level / abbys_time / abbys_direct_pass:
      - Mode 1 塑流圜影: single-team (Abyss.Preset), Lv.40-70, 5 min, 7 stages
      - Mode 2 恒溯圜影: dual-team (Abyss.Preset + Abyss.SecondPreset), Lv.60-80, 10 min, unlocks after 塑流圜影Ⅶ
      - Mode 3 汐变圜影: dual-team rotating season (Abyss.Preset + Abyss.SecondPreset), Lv.70-90, unlocks after
        恒溯圜影Ⅶ, supports floor-skip recognition (abbys_direct_pass) and per-room selectable buff choices

    Safety & scheduling rules:
    - never overwrite a non-empty user-customized team on any stage
    - the first stage never cleared, then the one it unlocks, while they are won
    - then the stages short of three stars, the lowest first, as long as they gain stars
    - a stage lost, or won again without a new star, is not fought again the same day; Abyss.DailyTries such fights
      end the day
    - the progress a lost stage keeps is given up, it starts again at its first room (handle_abyss_resume)
    - claim first-clear boxes and star milestones (奖励馈赠)
    - a stage that gained nothing twice in a row waits for GrowTeamLevel to change or for MISS_DAYS days
    Nothing is charged, no stamina and no attempts; nothing is bought.
    """

    def abyss_modes_to_run(self, now=None) -> List[AbyssMode]:
        """
        Return ordered playable modes (Mode 1 -> Mode 2 -> active Mode 3 rotation).
        Skips Mode 3 automatically during off-season gaps (汐变之契关闭).
        """
        modes = []
        for info in abyss_mode_registry(now=now).values():
            if info.active:
                modes.append(info.mode)
            else:
                logger.info(f'{info.name}: no active rotation right now (汐变之契关闭), skip')
        return modes

    def abyss_stage_waits(self, stage):
        """
        Args:
            stage (AbyssStage):

        Returns:
            bool: If the stage gained nothing too often in a row to be fought today
        """
        miss = misses_load(self.config.Abyss.Misses).get(stage.id)
        if miss is None:
            return False
        times, level, day = miss
        if day == server_day():
            logger.info(f'{stage.cn} gained nothing today, its next try is tomorrow')
            return True
        if times < MISS_TIMES:
            return False
        now = self.config.GrowTeamLevel.Value
        if now and level and now != level:
            logger.info(f'{stage.cn} gained nothing {times} times in a row, the team grew '
                        f'(weakest Lv.{level} -> Lv.{now}): fight it again')
            return False
        try:
            days = (date.fromisoformat(server_day()) - date.fromisoformat(day)).days
        except ValueError:
            return False
        if days >= MISS_DAYS:
            logger.info(f'{stage.cn} gained nothing {times} times in a row, {days} days ago: fight it again')
            return False
        logger.info(f'{stage.cn} gained nothing {times} times in a row (last {day}), '
                    f'wait for the team to grow or for {MISS_DAYS} days')
        return True

    def abyss_stage_run(self, mode, stage):
        """
        Returns:
            bool | None: If won, None if the stage could not be opened or have a team

        Pages:
            in: page_abyss_stages
            out: page_abyss_stages
        """
        logger.hr(f'{stage.cn} Lv.{stage.level} ({stage.teams} team{"s" if stage.teams > 1 else ""})', level=1)
        self._abyss_stage = stage
        self._abyss_room_index = 0
        if not self.abyss_stage_open(mode, stage.index):
            return None
        if not self.abyss_teams_fill(stage):
            return None
        for room_idx, room in enumerate(stage.rooms):
            if room.buff_choices:
                self.abyss_buff_choose(stage, room_index=room_idx, click=False)
        won = self.abyss_fight()
        if won:
            self.abyss_boxes_claim(mode, skip_first_screenshot=False)
        else:
            self.abyss_stage_record(stage, gained=False, lost=True)
            if self.abyss_progress_kept:
                # Out in the world: in again, or the day ends at the question of the stage in progress
                self.ui_ensure(page_abyss)
                self.abyss_mode_enter(mode)
        return won

    def abyss_mode_run(self, mode, now=None):
        """
        Run all eligible stages and claim boxes & milestones for ``mode`` (Mode 1, 2, or 3).

        Returns:
            dict: Summary with ``mode``, ``entered``, ``stars``, ``cleared_last``, ``skipped_floors``, ``reason``

        Pages:
            in: page_abyss
            out: page_abyss_stages
        """
        self._abyss_now = now
        stages = abyss_mode_stages(mode, now=now)
        if not stages:
            logger.info(f'{mode.cn}: no stages active right now, skip')
            return {
                'mode': mode.id, 'entered': False, 'stars': None,
                'cleared_last': False, 'skipped_floors': [], 'reason': 'inactive',
            }
        self._abyss_expected_stars = sum(s.max_stars for s in stages)
        if not self.abyss_mode_enter(mode):
            return {
                'mode': mode.id, 'entered': False, 'stars': None,
                'cleared_last': False, 'skipped_floors': [], 'reason': 'locked',
            }
        if mode.rotating:
            from tasks.tool.team import abyss_tide_open
            rotation = mode.rotation(now)
            abyss_tide_open(self.config.config_name, rotation.id if rotation is not None else 0)
        if mode.teams >= 2 and self.config.Abyss.Teams == 'auto' and self.abyss_pair is None \
                and self.abyss_pair_wanted():
            # Open: the two teams are planned on 编队, then back to the mode through the menu, not the field: an
            # enemy that comes near there starts a fight and the menu does not open in it (交战状态下无法进行该操作,
            # live 12-18)
            self.abyss_pair_plan()
            self.ui_ensure(page_abyss)
            if not self.abyss_mode_enter(mode):
                return {
                    'mode': mode.id, 'entered': False, 'stars': None,
                    'cleared_last': False, 'skipped_floors': [], 'reason': 'locked',
                }
        self.abyss_boxes_claim(mode)
        # A stage won and its stars before the fight, what it gained shows on the next read of the list
        fought = None
        skipped_floors: List[int] = []
        cleared_last = False
        while 1:
            cards = self.abyss_cards_all(mode)
            stars = self.abyss_stars()
            if stars is not None and mode.id == 1:
                self.config.AbyssStars.set(stars)
            read = [cards[s.index].stars if s.index in cards else None for s in stages]
            if stars is not None and None in read:
                # Cards that never showed their three stars whole (cut by the edge of the screen, or beyond the end
                # the list scrolled to): the counter of the mode says what is left for them, none if it is all read,
                # or the one card left a number it can have
                known = sum(r for r in read if r is not None)
                left = stars - known
                unread = [i for i, r in enumerate(read) if r is None]
                if left in (0, 3 * len(unread)) or (len(unread) == 1 and 0 <= left <= 3):
                    logger.info(f'Stars of stages {[i + 1 for i in unread]} not readable, '
                                f'the mode counter leaves {left}')
                    for i in unread:
                        # Nothing left for them, all of it for them, or the one card left a number it can have
                        read[i] = left // len(unread)
                        if stages[i].index in cards:
                            cards[stages[i].index].stars = read[i]
                        else:
                            # Beyond the end the list scrolled to: the stages unlock one after another, a stage
                            # after one without stars is locked
                            cards[stages[i].index] = AbyssCard(
                                index=stages[i].index, label=(0, 0, 0, 0), locked=read[i] == 0, stars=read[i])
            if stars is None or None in read or sum(read) != stars:
                logger.warning(f'Stars of the stages {read} do not add up to {stars}, read again next time')
                break
            if not skipped_floors and mode.direct_pass:
                detected = abyss_direct_pass_floors(cards, stages, mode)
                if detected:
                    skipped_floors = detected
                    logger.info(f'{mode.cn}: recognized direct-pass floors {skipped_floors} '
                                f'(abbys_direct_pass), starting from stage {ROMAN[skipped_floors[-1] + 1]}')
            cleared_last = bool(read and read[-1] and read[-1] > 0)
            if fought is not None:
                stage, before = fought
                self.abyss_stage_record(stage, gained=read[stage.index - 1] > before)
                fought = None
            if self.abyss_tries_left() <= 0:
                logger.info(f'{self.config.Abyss.DailyTries} fights gained nothing today, the next try is tomorrow')
                break
            # The first stage never cleared, the stages unlock one after another
            progress = [s for s in stages if cards[s.index].locked is False and cards[s.index].stars == 0]
            if progress and not self.abyss_stage_waits(progress[0]):
                stage = progress[0]
            else:
                # The stages short of three stars, the lowest (the easiest to speed up) first, each once a day
                missing = [s for s in stages if 0 < cards[s.index].stars < 3 and not self.abyss_stage_waits(s)]
                if not missing:
                    logger.info(f'{mode.cn}: no stage short of three stars to fight again today')
                    break
                stage = missing[0]
                logger.info(f'{stage.cn} has {cards[stage.index].stars} stars, fight it again for the others')
            won = self.abyss_stage_run(mode, stage)
            if won is None:
                break
            if won:
                fought = (stage, cards[stage.index].stars)
        self.abyss_rewards_claim(skip_first_screenshot=False)
        stars = self.abyss_stars()
        if stars is not None and mode.id == 1:
            self.config.AbyssStars.set(stars)
        logger.attr(f'AbyssStars_{mode.id}' if mode.id != 1 else 'AbyssStars', stars)
        return {
            'mode': mode.id,
            'entered': True,
            'stars': stars,
            'cleared_last': cleared_last,
            'skipped_floors': skipped_floors,
            'reason': 'done',
        }

    @alasio_task('Abyss')
    def run(self):
        # A fight left on screen is finished first: look at the screen now, not at a frame of before the task
        self.combat_leftover(skip_first_screenshot=False)
        if self.is_in_main():
            # The menu does not open in a fight of the field
            self.field_leave_combat()
        try:
            for mode in self.abyss_modes_to_run():
                if self.abyss_tries_left() <= 0:
                    logger.info('No try left today, stop before entering next Abyss mode')
                    break
                self.ui_ensure(page_abyss)
                if self.abyss_resumed:
                    self.abyss_resume_fight()
                    self.ui_ensure(page_abyss)
                result = self.abyss_mode_run(mode)
                if not result['entered'] or not result['cleared_last']:
                    # Next mode unlocks only after clearing the final stage (VII) of the previous mode
                    break
        except AbyssOverToday:
            logger.info('A stage is in progress and no try is left today, the next one is tomorrow')
        # A run started indoors ends indoors: out, where the big map opens, for the World tasks after this one
        self.abyss_end_outdoors()
        self.config.task_delay(server_update=True)
