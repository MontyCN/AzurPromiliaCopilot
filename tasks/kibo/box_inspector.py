"""
Live-calibrated 1280x720 UI inspector for 奇波小屋 (`page_kibo`), bridging visual OCR/badge
detection straight into `tasks.kibo.box_rules` (`KiboRecord`, `evaluate_kibo`). The task is tasks/kibo/box.py.

Safety invariant:
    - NEVER unlocks a locked kibo. `box_lock_current()` only transitions unlocked -> locked on precious specimens
      (shiny/starlight/rare, gold or rainbow crown, gold gene, 6SSS, or policy-protected).
    - Releases nothing by itself: `box_safe_release()` takes the kibo tasks/kibo/release.py chose, reads each one again
      and keeps every one that differs or that the game marks or asks about. What was not read is kept.
"""
import re
from difflib import SequenceMatcher

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.grow.kibo_grade.asset import (
    KIBO_GRADE_A,
    KIBO_GRADE_B,
    KIBO_GRADE_C,
    KIBO_GRADE_D,
    KIBO_GRADE_E,
    KIBO_GRADE_F,
    KIBO_GRADE_S,
    KIBO_GRADE_SS,
)
from module.base.button import ClickButton, get_button
from module.base.words import has_any_word, has_word, new_kanji, variants
from module.ocr.ocr import Digit, Ocr
from tasks.base.ui import UI
from tasks.kibo.box_rules import (
    BoxReleasePolicy,
    KiboRecord,
    evaluate_kibo,
    parse_kibo_genes,
)
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.shiny import is_shiny_name

# 6x5 grid (30 slots per box) calibrated on live 1280x720 page_kibo capture
KIBO_GRID_COLS = 6
KIBO_GRID_ROWS = 5
KIBO_GRID_ORIGIN = (125, 115)
KIBO_GRID_STRIDE = (104, 110)
KIBO_GRID_HALF = 32

# Box navigation and bottom controls
KIBO_BOX_PREV = ClickButton((25, 346, 56, 376), name='KIBO_BOX_PREV')
KIBO_BOX_NEXT = ClickButton((710, 346, 740, 376), name='KIBO_BOX_NEXT')
OCR_KIBO_BOX_TITLE = (55, 650, 215, 688)
# The number of the box before its name, 「01 奇波小屋」 (the name can be renamed, the number stays)
OCR_KIBO_BOX_INDEX = Digit((60, 652, 100, 686), name='OCR_KIBO_BOX_INDEX')
KIBO_BOX_TITLE_AREA = (60, 652, 200, 686)
# Slots of a box, game table `game`: PET_BOX_LIMIT 30. How many boxes there are is seen by turning them (PET_BOX_NUM is
# 20 in 1.0, 80 are announced for 1.1); their number has two digits
PET_BOX_MAX = 99
PET_BOX_LIMIT = KIBO_GRID_ROWS * KIBO_GRID_COLS
KIBO_FILTER_BUTTON = ClickButton((280, 652, 322, 686), name='KIBO_FILTER_BUTTON')
KIBO_SORT_BUTTON = ClickButton((332, 652, 475, 686), name='KIBO_SORT_BUTTON')
KIBO_RELEASE_BUTTON = ClickButton((494, 652, 624, 686), name='KIBO_RELEASE_BUTTON')
KIBO_ORGANIZE_BUTTON = ClickButton((640, 652, 770, 686), name='KIBO_ORGANIZE_BUTTON')

# Release selection mode controls (live-calibrated on 1280x720 page_kibo 放生 mode)
KIBO_RELEASE_QUICK = ClickButton((520, 650, 690, 686), name='KIBO_RELEASE_QUICK')
KIBO_RELEASE_RESET = ClickButton((785, 650, 825, 686), name='KIBO_RELEASE_RESET')
# (the JP client puts 選択済み：N further right, in the button of お別れする)
OCR_KIBO_RELEASE_COUNT = (860, 650, 1160, 685)
KIBO_RELEASE_CONFIRM = ClickButton((850, 646, 1172, 688), name='KIBO_RELEASE_CONFIRM')
KIBO_RELEASE_CANCEL = ClickButton((1190, 650, 1230, 688), name='KIBO_RELEASE_CANCEL')
PROTECTED_STATUS_PILLS = ('特殊', '家园中', '出战中', '编队中', '骑乘中')
# A pill is there, its words are none of the above
UNKNOWN_PILL = '?'
# Text of the dialogs of a release. 是否确认放生如下奇波？ alone is confirmed; the game puts a warning before it or asks
# something else for 高等级, 已上阵, 特殊个体, 星彩, 异色 and locked kibo, none of them is ever confirmed
OCR_RELEASE_DIALOG = Ocr((280, 130, 1000, 620), name='OCR_RELEASE_DIALOG')
RELEASE_QUESTION = '是否确认放生如下奇波？'
RELEASE_WARNINGS = ('注意', '其中包括', '高等级', '已上阵', '特殊', '星彩', '异色', '闪光', '珍迹', '锁定',
                    '含まれ', 'ロック')

# Right-hand inspector panel ROIs (calibrated on live 1280x720 page_kibo capture)
OCR_KIBO_RATING = (825, 72, 945, 102)
OCR_KIBO_NAME_LVL = (830, 100, 1035, 134)
# Left end of the name, without and with a crown before it
KIBO_NAME_X = (843, 861)
KIBO_CROWN_ICON_AREA = (832, 104, 860, 128)
KIBO_LOCK_BUTTON = ClickButton((1034, 103, 1060, 130), name='KIBO_LOCK_BUTTON')
KIBO_TAB_COMBAT = ClickButton((816, 434, 1020, 470), name='KIBO_TAB_COMBAT')
KIBO_TAB_BASIC = ClickButton((1020, 434, 1226, 470), name='KIBO_TAB_BASIC')
# The chips of the factors, two a row. The panel shows two rows and the upper edge of a third one; a kibo holds up to 8
KIBO_FACTOR_X = ((832, 1014), (1034, 1216))
KIBO_FACTOR_ROWS = ((560, 574), (590, 604), (616, 628))
# The panel does not scroll: a tap on a chip opens 因子详情 with all of them, the last row at the bottom and the others
# above it. It is a white card over the grid; a tap on the empty top of the page closes it
KIBO_FACTOR_OPEN = ClickButton((840, 590, 1010, 604), name='KIBO_FACTOR_OPEN')
KIBO_FACTOR_CLOSE = ClickButton((560, 24, 700, 48), name='KIBO_FACTOR_CLOSE')
KIBO_LIST_X = ((256, 474), (492, 709))
KIBO_LIST_ROWS = (300, 401, 502, 603)
KIBO_LIST_EDGE = (238, 249)

# Six-stat radar grade ROIs around the hexagonal chart
OCR_KIBO_RADAR_AREAS = {
    'hp': (885, 195, 960, 226),
    'atk': (962, 256, 1025, 286),
    'def': (950, 348, 1015, 378),
    'mdef': (855, 384, 922, 414),
    'crit': (765, 322, 838, 354),
    'spd': (788, 244, 850, 274),
}

# The letter of a grade stands at the same place whatever the number after it (upper left corner of the letter)
KIBO_GRADE_POS = {
    'hp': (893, 202),
    'atk': (972, 263),
    'def': (955, 355),
    'mdef': (861, 391),
    'crit': (773, 330),
    'spd': (798, 250),
}
KIBO_GRADES = {
    'SS': KIBO_GRADE_SS,
    'S': KIBO_GRADE_S,
    'A': KIBO_GRADE_A,
    'B': KIBO_GRADE_B,
    'C': KIBO_GRADE_C,
    'D': KIBO_GRADE_D,
    'E': KIBO_GRADE_E,
    'F': KIBO_GRADE_F,
}

_GRADE_RE = re.compile(r'^(SSS|SS|S|A|B|C|D|E|F)\b|^(SSS|SS|S|A|B|C|D|E|F)(?=\d)', re.IGNORECASE)
_LEVEL_RE = re.compile(r'(\d+)\s*/\s*(\d+)')
_RELEASE_COUNT_RE = re.compile(r'(?:已选|選択済み)\s*[:：]?\s*(\d+)')
_SCORE_RE = re.compile(r'(\d[\d,.]*)\s*$')
_NAME_LEVEL_RE = re.compile(r'^(.*\D)(\d{1,2})$')


def kibo_slot_center(row: int, col: int) -> tuple[int, int]:
    """Center (x, y) of grid cell (row, col) on 1280x720 page_kibo."""
    return (
        KIBO_GRID_ORIGIN[0] + col * KIBO_GRID_STRIDE[0],
        KIBO_GRID_ORIGIN[1] + row * KIBO_GRID_STRIDE[1],
    )


def kibo_slot_button(row: int, col: int) -> ClickButton:
    """Clickable button area for grid cell (row, col)."""
    cx, cy = kibo_slot_center(row, col)
    return ClickButton(
        (cx - KIBO_GRID_HALF, cy - KIBO_GRID_HALF, cx + KIBO_GRID_HALF, cy + KIBO_GRID_HALF),
        name=f'KIBO_SLOT_R{row}C{col}',
    )


def _gold_pixel_count(patch: np.ndarray) -> int:
    if patch is None or patch.size == 0:
        return 0
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    mask = (hsv[:, :, 0] >= 12) & (hsv[:, :, 0] <= 32) & (hsv[:, :, 1] >= 100) & (hsv[:, :, 2] >= 150)
    return int(mask.sum())


def kibo_slot_is_locked(image: np.ndarray, row: int, col: int, threshold: int = 22) -> bool:
    """
    Detect the golden padlock icon at the bottom-right corner of grid cell (row, col).
    Calibrated on live page_kibo: unlocked cells have 0-9 gold px; locked cells have 37-47 gold px.
    """
    cx, cy = kibo_slot_center(row, col)
    y1, y2 = max(0, cy + 8), min(image.shape[0], cy + 34)
    x1, x2 = max(0, cx + 24), min(image.shape[1], cx + 50)
    return _gold_pixel_count(image[y1:y2, x1:x2]) >= threshold


def kibo_slot_has_crown(image: np.ndarray, row: int, col: int, threshold: int = 80) -> bool:
    """
    Detect the golden crown above grid cell (row, col): 125-233 gold px on the 13 gold crowns of the CN and JP boxes
    looked at, 39 at most on the other slots (yellow kibo under a silver crown or none).
    """
    cx, cy = kibo_slot_center(row, col)
    return _gold_pixel_count(image[max(0, cy - 48):cy - 32, cx - 14:cx + 14]) >= threshold


def kibo_inspector_has_crown(image: np.ndarray) -> bool:
    """
    The crown before the name of the selected kibo, gold (sum of the six grades 9-12, table pet_talent) or rainbow
    (13 and more). Bronze and silver are ordinary kibo.
    """
    x1, y1, x2, y2 = KIBO_CROWN_ICON_AREA
    hsv = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2HSV)
    hue, sat, val = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    gold = (hue >= 12) & (hue <= 32) & (sat >= 60) & (val >= 150)
    rainbow = (hue >= 90) & (hue <= 118) & (sat >= 60) & (val >= 150)
    return int(gold.sum()) >= 150 or int(rainbow.sum()) >= 30


def _factor_chip(patch: np.ndarray) -> str:
    """'gold' or 'other', '' if there is no chip"""
    # the panel without a chip is flat: std 0.2-2.7, a chip 16 and more
    if float(patch.std(axis=(0, 1)).mean()) < 8:
        return ''
    hue, sat, _ = np.median(cv2.cvtColor(patch, cv2.COLOR_RGB2HSV).reshape(-1, 3), axis=0)
    return 'gold' if 10 <= hue <= 30 and sat >= 100 else 'other'


def kibo_factor_chips(image: np.ndarray) -> list[list[str]]:
    """
    Returns:
        list[list[str]]: 'gold' or 'other' for each factor chip of the panel, one list for each of the three rows
    """
    return [[chip for x1, x2 in KIBO_FACTOR_X if (chip := _factor_chip(image[y1:y2, x1:x2]))]
            for y1, y2 in KIBO_FACTOR_ROWS]


def kibo_factor_list(image: np.ndarray) -> list[tuple[tuple[int, int, int, int], str]]:
    """
    Returns:
        list[tuple[tuple, str]]: (area of the name, 'gold' or 'other') of every factor in the open 因子详情, [] if it is
            not open. Only a list of three rows and more is looked for, less fit in the panel
    """
    def card(y1, y2):
        # the edge of the card is plain white: std 3 and min 233, over the grid 48 and more
        edge = image[y1:y2, KIBO_LIST_EDGE[0]:KIBO_LIST_EDGE[1]]
        return float(edge.std(axis=(0, 1)).mean()) < 6 and int(edge.min()) > 200

    if not card(400, 676):
        return []
    out = []
    for y in KIBO_LIST_ROWS if card(300, 400) else KIBO_LIST_ROWS[1:]:
        for x1, x2 in KIBO_LIST_X:
            chip = _factor_chip(image[y - 9:y + 9, x1 + 100:x2 - 4])
            if chip:
                out.append(((x1 + 90, y - 13, x2, y + 13), chip))
    return out


def kibo_stat_grade(image: np.ndarray, stat: str) -> str:
    """
    The grade letter before a stat of the panel by its shape: 0.88 and more on the right one, the next 0.13 lower.

    Returns:
        str: '' if no letter is clear, a panel that is still fading in or a grade without a template (SSS)
    """
    x, y = KIBO_GRADE_POS[stat]
    luma = cv2.cvtColor(image[y - 4:y + 20, x - 5:x + 25], cv2.COLOR_RGB2GRAY)
    scores = sorted(
        ((max(float(cv2.matchTemplate(luma, t.image_luma, cv2.TM_CCOEFF_NORMED).max())
              for t in get_button(asset).templates), grade) for grade, asset in KIBO_GRADES.items()), reverse=True)
    (best, grade), (second, _) = scores[:2]
    return grade if best >= 0.82 and best - second >= 0.08 else ''


def kibo_slot_is_selected(image: np.ndarray, row: int, col: int) -> bool:
    """The light blue glow at the foot of the selected slot: blue over red by 29-37, the other slots 2 at most"""
    cx, cy = kibo_slot_center(row, col)
    sides = np.concatenate([image[cy + 20:cy + 30, cx - 46:cx - 42].reshape(-1, 3),
                            image[cy + 20:cy + 30, cx + 42:cx + 46].reshape(-1, 3)]).astype(int)
    return float(np.median(sides[:, 2] - sides[:, 0])) >= 15


def kibo_slot_score(image: np.ndarray, row: int, col: int) -> int:
    """The score under grid cell (row, col), 0 if unread. The panel shows the same number (`kibo_panel_score`)"""
    cx, cy = kibo_slot_center(row, col)
    return Digit((cx - 24, cy + 30, cx + 38, cy + 50), name='KiboSlotScore').ocr_single_line(image)


def kibo_panel_score(image: np.ndarray) -> int:
    """The score of the selected kibo, 23027 of 「SSS 23027」, 0 if unread"""
    text = ''.join(r.ocr_text for r in Ocr(OCR_KIBO_RATING, name='KiboPanelScore').detect_and_ocr(image))
    m = _SCORE_RE.search(text)
    return int(re.sub(r'\D', '', m.group(1))) if m else 0


def kibo_slot_is_occupied(image: np.ndarray, row: int, col: int, std_threshold: float = 38.0) -> bool:
    """
    Heuristic check for whether grid cell (row, col) contains a kibo portrait vs empty parchment slot.
    Live-calibrated on 60 slots across page_kibo Box 01-02: empty slots std 10.8-26.1; occupied slots std 50.4-69.2.
    """
    cx, cy = kibo_slot_center(row, col)
    y1, y2 = max(0, cy - 26), min(image.shape[0], cy + 26)
    x1, x2 = max(0, cx - 26), min(image.shape[1], cx + 26)
    patch = image[y1:y2, x1:x2]
    if patch is None or patch.size == 0:
        return False
    return float(patch.std()) >= std_threshold


def box_occupied_slots(image: np.ndarray) -> list[tuple[int, int]]:
    """(row, col) of the slots of the box on screen that hold a kibo, row by row."""
    return [
        (r, c)
        for r in range(KIBO_GRID_ROWS)
        for c in range(KIBO_GRID_COLS)
        if kibo_slot_is_occupied(image, r, c)
    ]


def kibo_slot_has_pill(image: np.ndarray, row: int, col: int) -> bool:
    """
    The light blue status pill under a slot of the 放生 mode: blue over red by 23-30 on the pills, 3 at most without
    """
    cx, cy = kibo_slot_center(row, col)
    patch = image[cy + 48:cy + 60, cx - 36:cx + 36].astype(int)
    return patch.size > 0 and float((patch[:, :, 2] - patch[:, :, 0]).mean()) >= 13


def kibo_slot_release_status(image: np.ndarray, row: int, col: int, ocr_fn=None) -> str:
    """
    Read the live status pill directly beneath grid cell (row, col) in `放生` mode.

    Returns:
        str: One of PROTECTED_STATUS_PILLS whatever the language of the screen, UNKNOWN_PILL for a pill that says
            something else or is not read, '' for a slot without a pill
    """
    cx, cy = kibo_slot_center(row, col)
    area = (
        max(0, cx - 44),
        max(0, cy + 42),
        min(image.shape[1], cx + 44),
        min(image.shape[0], cy + 68),
    )
    if ocr_fn is not None:
        lines = list(ocr_fn(area, f'KiboSlotPill_R{row}C{col}'))
    else:
        lines = [r.ocr_text for r in Ocr(area, name=f'KiboSlotPill_R{row}C{col}').detect_and_ocr(image)]
    joined = ''.join(str(t or '').strip() for t in lines)
    for pill in PROTECTED_STATUS_PILLS:
        if has_word(joined, pill):
            return pill
    # Five words only, one misread character of three leaves no doubt which one it is
    ratio, pill = max((SequenceMatcher(None, new_kanji(joined), word).ratio(), pill)
                      for pill in PROTECTED_STATUS_PILLS for word in variants(pill))
    if ratio > 0.6:
        return pill
    if kibo_slot_has_pill(image, row, col) or re.search(r'[\u3040-\u30ff\u4e00-\u9fff]', joined):
        return UNKNOWN_PILL
    return ''


def kibo_parse_release_count(text: str) -> int | None:
    """Parse `'已选:3'` / `'已选：0'` from `OCR_KIBO_RELEASE_COUNT`."""
    m = _RELEASE_COUNT_RE.search(str(text or '').replace(' ', ''))
    return int(m.group(1)) if m else None


def kibo_read_release_count(image: np.ndarray, ocr_fn=None) -> int | None:
    """Read the selected count in `放生` selection mode from `OCR_KIBO_RELEASE_COUNT`."""
    if ocr_fn is not None:
        lines = list(ocr_fn(OCR_KIBO_RELEASE_COUNT, 'KiboReleaseCount'))
    else:
        lines = [r.ocr_text for r in Ocr(OCR_KIBO_RELEASE_COUNT, name='KiboReleaseCount').detect_and_ocr(image)]
    return kibo_parse_release_count(''.join(str(t or '') for t in lines))


def kibo_inspector_is_locked(image: np.ndarray, threshold: int = 20) -> bool:
    """
    Detect whether the inspector padlock toggle `(1034, 103, 1060, 130)` shows the locked gold state.
    Unlocked padlock is neutral grey (0 gold px, max R-B <= 16).
    """
    x1, y1, x2, y2 = KIBO_LOCK_BUTTON.area
    patch = image[y1:y2, x1:x2]
    return _gold_pixel_count(patch) >= threshold


def kibo_parse_stat_grade(text: str) -> str:
    """Extract canonical aptitude grade ('SSS'..'F') from radar OCR like 'C7,936', 'A38.5%', 'SSS12000'."""
    cleaned = str(text or '').strip().replace(' ', '')
    m = _GRADE_RE.match(cleaned)
    if not m:
        return ''
    return (m.group(1) or m.group(2) or '').upper()


def kibo_parse_name_level(texts: list[str]) -> tuple[str, int]:
    """Parse (species_name, level) from OCR lines in `OCR_KIBO_NAME_LVL` (e.g. ['菜鸡', '50/60'])."""
    name = ''
    level = 1
    for raw in texts:
        s = str(raw or '').strip()
        if not s:
            continue
        m = _LEVEL_RE.search(s)
        if m:
            level = int(m.group(1))
            prefix = s[:m.start()].strip()
            if prefix and not name:
                name = prefix
            continue
        if not name:
            name = s
            # the JP client: 「異彩のモルフォーレ70」 with a small /80 that is not read
            m = _NAME_LEVEL_RE.match(s)
            if m:
                name, level = m.group(1).strip(), int(m.group(2))
    return name, level


def kibo_species_named(name: str) -> KiboSpecies | None:
    """
    The species of a kibo name: the name itself, a special one that holds it (异色幻蝶), or a name of three characters
    and more with one of them misread (莲尾狐 for 蓬尾狐). Names given by the player are none.
    """
    if not name:
        return None
    if is_shiny_name(name):
        return KiboSpecies.find_ocr(name)
    species = KiboSpecies.find_or_none(name)
    if species is not None or len(name) < 3:
        return species
    near = {s for s in KiboSpecies.instances.values() for text in (s.cn, s.jp)
            if len(text) == len(name) and sum(a != b for a, b in zip(text, name)) == 1}
    return near.pop() if len(near) == 1 else None


def kibo_name_again(image: np.ndarray, name: str) -> str:
    """
    Read a name that is no species once more, with nothing but its characters in the picture: 加杜 is read as 加社 with
    the crown and the pencil beside it.

    Returns:
        str: The name of a species that differs from `name` in a part of its characters only, '' if there is none: a
            name the player gave
    """
    for x in KIBO_NAME_X:
        again = Ocr((x, 102, x + 15 * len(name) + 5, 128), name='KiboName').ocr_single_line(image)
        if len(again) == len(name) and any(a == b for a, b in zip(again, name)) \
                and KiboSpecies.find_or_none(again) is not None:
            return again
    return ''


def kibo_factor_names(image: np.ndarray, areas, ocr_fn=None) -> list[str]:
    """The names of the factors the game knows, one line of text for each area"""
    if ocr_fn is not None:
        lines = [text for area in areas for text in ocr_fn(area, 'KiboFactor')]
    else:
        lines = [Ocr(area, name='KiboFactor').ocr_single_line(image) for area in areas]
    return [g.name for g in parse_kibo_genes(lines) if g.matched]


def kibo_read_inspector(
    image: np.ndarray,
    *,
    slot_index: int = 0,
    row: int | None = None,
    col: int | None = None,
    ocr_fn=None,
) -> KiboRecord:
    """
    Read the currently selected kibo's metadata, six-stat radar grades, DNA genes, and lock status
    from a 1280x720 `page_kibo` screenshot into a `KiboRecord`.
    """
    def _ocr_lines(area, name):
        if ocr_fn is not None:
            return list(ocr_fn(area, name))
        return [r.ocr_text for r in Ocr(area, name=name).detect_and_ocr(image)]

    unread = []
    name_lines = _ocr_lines(OCR_KIBO_NAME_LVL, 'KiboNameLvl')
    species_name, level = kibo_parse_name_level(name_lines)
    is_shiny = is_shiny_name(species_name)
    # A name that is no species: a misread, or one the player gave to a kibo of value
    species = kibo_species_named(species_name)
    if species is None and species_name and not is_shiny and ocr_fn is None:
        species_name = kibo_name_again(image, species_name) or species_name
        species = kibo_species_named(species_name)
    if species is None:
        unread.append('name')
    if not any(re.search(r'\d', str(t or '')) for t in name_lines):
        unread.append('level')

    stats = {}
    for stat_key, area in OCR_KIBO_RADAR_AREAS.items():
        grade = kibo_stat_grade(image, stat_key)
        if not grade:
            # SSS has no template yet
            lines = _ocr_lines(area, f'KiboStat_{stat_key}')
            grade = kibo_parse_stat_grade(lines[0]) if lines else ''
        if grade:
            stats[stat_key] = grade
    if len(stats) < len(OCR_KIBO_RADAR_AREAS):
        unread.append('grades')

    chips = kibo_factor_chips(image)
    # A tier is read off the right end of the chip, 先天 lies over the left one
    areas = [(x1 + 66, y1 - 5, x2 + 3, y2 + 5) for row_chips, (y1, y2) in zip(chips[:2], KIBO_FACTOR_ROWS)
             for _, (x1, x2) in zip(row_chips, KIBO_FACTOR_X)]
    gene_names = kibo_factor_names(image, areas, ocr_fn=ocr_fn)
    # Every chip has its name, and there is no third row that the panel cuts off
    if not areas or chips[2] or len(gene_names) != len(areas):
        unread.append('factors')

    pill = ''
    is_locked = kibo_inspector_is_locked(image)
    has_crown = kibo_inspector_has_crown(image)
    if row is not None and col is not None:
        if kibo_slot_is_locked(image, row, col):
            is_locked = True
        if kibo_slot_has_crown(image, row, col):
            has_crown = True
        # Only the 放生 mode shows them
        pill = kibo_slot_release_status(image, row, col, ocr_fn=ocr_fn) if kibo_slot_has_pill(image, row, col) else ''

    return KiboRecord(
        species_id=species.id if species is not None else 0,
        species_name=species_name,
        is_shiny=is_shiny and not has_any_word(species_name, '星彩', '珍迹'),
        is_starlight=has_word(species_name, '星彩'),
        is_rare=has_word(species_name, '珍迹') or pill == '特殊',
        has_crown=has_crown,
        is_locked=is_locked,
        is_in_team=pill in ('出战中', '编队中', '骑乘中'),
        is_working=pill in ('家园中', UNKNOWN_PILL),
        stats=stats,
        genes=gene_names,
        level=level,
        slot_index=slot_index,
        has_gold_factor=any('gold' in row_chips for row_chips in chips),
        unread=tuple(unread),
    )


def same_kibo(a: KiboRecord, b: KiboRecord) -> bool:
    """If two reads of a slot say the same"""
    return (a.species_name, a.level, a.stats, a.genes) == (b.species_name, b.level, b.stats, b.genes)


def release_dialog_plain(text: str) -> bool:
    """
    Args:
        text: Text of a dialog of the 放生 mode

    Returns:
        bool: If it only asks to confirm the release, without a warning about what is among the kibo
    """
    text = ''.join(str(text or '').split())
    if has_any_word(text, *RELEASE_WARNINGS):
        return False
    return has_word(text, RELEASE_QUESTION) or has_word(text, RELEASE_QUESTION.rstrip('？'))


class KiboBoxInspector(UI):
    """
    Read-only inspection and protective auto-locking mixin for 奇波小屋 (`page_kibo`).
    """

    def box_inspect_slot(self, row: int, col: int, slot_index: int = 0) -> KiboRecord:
        """
        Select grid cell (row, col) and read its panel, once the panel shows the kibo of the cell: the cell is the
        selected one and both show the same score. A read that misses a part is repeated, what stays missing is in
        `unread`; a panel that never shows the kibo is unread as a whole ('panel').
        """
        score = kibo_slot_score(self.device.image, row, col)
        button = kibo_slot_button(row, col)
        self.interval_clear(button)
        record = None
        reads = 0
        shows = False
        # The panel fades in: its letters are looked at before the slow reading, for a while
        fade = Timer(1.2, count=3)
        for _ in self.loop(timeout=(5, 8)):
            image = self.device.image
            if not kibo_slot_is_selected(image, row, col):
                self.click_interval(button, interval=1.5)
                shows = False
                continue
            if not shows:
                if not score or kibo_panel_score(image) != score:
                    continue
                shows = True
                fade.reset()
            if not all(kibo_stat_grade(image, stat) for stat in KIBO_GRADE_POS) and not fade.reached():
                continue
            record = kibo_read_inspector(image, slot_index=slot_index, row=row, col=col)
            reads += 1
            if 'factors' in record.unread and kibo_factor_chips(image)[2]:
                self.box_factor_list(record)
            if not record.unread or reads >= 3:
                break
        # Thirty slots are thirty clicks of their own
        self.device.click_record_remove(button)
        if record is None:
            logger.warning(f'KiboBox: the panel of slot ({row},{col}) did not show, score {score}')
            return KiboRecord(species_id=0, slot_index=slot_index, unread=('panel',))
        if record.unread:
            logger.info(f'KiboBox: slot ({row},{col}) {record.species_name}: {record.unread} not read, it stays')
        return record

    def box_factor_list(self, record: KiboRecord):
        """
        Read the factors of the kibo on the panel from 因子详情, for one with more of them than the panel shows, or
        with one that was not read there. `record` gets them, its 'factors' stay unread if one is still missing.

        Pages:
            in: page_kibo, a slot selected
            out: page_kibo
        """
        chips = [chip for row_chips in kibo_factor_chips(self.device.image) for chip in row_chips]
        if len(chips) <= 4:
            # a list of two rows is not looked for
            return
        self.interval_clear(KIBO_FACTOR_OPEN)
        found = []
        for _ in self.loop(timeout=(4, 6)):
            now = kibo_factor_list(self.device.image)
            # twice the same number, the list opens with a movement
            if now and len(now) == len(found) and len(now) >= len(chips):
                break
            found = now
            if not now:
                self.click_interval(KIBO_FACTOR_OPEN, interval=2)
        if len(found) >= len(chips):
            names = kibo_factor_names(self.device.image, [area for area, _ in found])
            if len(names) == len(found):
                record.genes = names
                record.has_gold_factor = any(chip == 'gold' for _, chip in found)
                record.unread = tuple(u for u in record.unread if u != 'factors')
        else:
            logger.warning(f'KiboBox: the list of {len(chips)} factors did not open')
        self.interval_clear(KIBO_FACTOR_CLOSE)
        for _ in self.loop(timeout=(4, 6)):
            if not kibo_factor_list(self.device.image):
                break
            self.click_interval(KIBO_FACTOR_CLOSE, interval=1.5)
        self.device.click_record_remove(KIBO_FACTOR_OPEN)
        self.device.click_record_remove(KIBO_FACTOR_CLOSE)

    def box_lock_current(self) -> bool:
        """
        Protectively lock the currently inspected kibo if it is unlocked.
        NEVER unlocks an already-locked kibo.

        Returns:
            bool: True if now locked
        """
        if kibo_inspector_is_locked(self.device.image):
            return True
        lock_wait = Timer(2.0, count=3).start()
        for _ in self.loop(timeout=5):
            if kibo_inspector_is_locked(self.device.image):
                logger.info('KiboBox: locked precious kibo')
                return True
            if self.click_interval(KIBO_LOCK_BUTTON, interval=1.2):
                continue
            if lock_wait.reached():
                break
        return kibo_inspector_is_locked(self.device.image)

    def box_verify_release(self, candidates, policy: BoxReleasePolicy) -> list[tuple[int, int, KiboRecord]]:
        """
        Read every candidate again: only one with the same whole panel as before and the same verdict stays.

        Pages:
            in: page_kibo
        """
        verified = []
        for row, col, rec in candidates:
            decision = evaluate_kibo(rec, policy=policy)
            if not decision.keep:
                again = self.box_inspect_slot(row, col, slot_index=rec.slot_index)
                if not same_kibo(rec, again):
                    logger.warning(f'KiboBox: slot ({row},{col}) reads {again.species_name} {again.genes}, '
                                   f'{rec.species_name} {rec.genes} before, it stays')
                    continue
                decision = evaluate_kibo(again, policy=policy)
            if decision.keep or decision.lock:
                logger.warning(f'KiboBox safe-release rejected protected kibo {rec.species_name}: {decision.reasons}')
                continue
            verified.append((row, col, rec))
        return verified

    def box_release_open(self) -> bool:
        """
        Pages:
            in: page_kibo
            out: page_kibo, 放生 mode
        """
        for _ in self.loop(timeout=(6, 10)):
            if kibo_read_release_count(self.device.image) is not None:
                return True
            self.click_interval(KIBO_RELEASE_BUTTON, interval=1.5)
        logger.warning('KiboBox: 放生 selection bar did not open, aborting release')
        return False

    def box_release_close(self):
        """
        Pages:
            in: page_kibo, any state of the 放生 mode
            out: page_kibo
        """
        for _ in self.loop(timeout=(10, 15)):
            if self.appear(POPUP_CONFIRM):
                self.handle_popup_cancel()
                continue
            if self.handle_reward():
                continue
            if kibo_read_release_count(self.device.image) is None:
                break
            self.click_interval(KIBO_RELEASE_CANCEL, interval=1.2)

    def box_release_select(self, row: int, col: int, count: int) -> bool:
        """
        Select a kibo in the 放生 mode.

        Args:
            count: Kibo selected before

        Returns:
            bool: If the counter went up by one. The game asks about a special, starlight or locked kibo: cancelled
        """
        button = kibo_slot_button(row, col)
        self.interval_clear(button)
        asked = False
        for _ in self.loop(timeout=(5, 8)):
            if self.appear(POPUP_CONFIRM):
                asked = True
                self.handle_popup_cancel()
                continue
            if asked:
                logger.warning(f'KiboBox: the game asks about the kibo of slot ({row},{col}), it stays')
                return False
            if kibo_read_release_count(self.device.image) == count + 1:
                return True
            # one tap: a second one would take it out of the selection again
            self.click_interval(button, interval=60)
        return False

    def box_release_confirm(self) -> bool:
        """
        放生, and the question after it if it is the plain one.

        The bar's 放生 is tapped once and never again: it opens the page 放生确认 (the kibo, what they give), whose
        确认 releases them without another question, and a second tap on the bar's place could hit it.

        Returns:
            bool: If the question was confirmed
        """
        confirmed = False
        self.interval_clear(KIBO_RELEASE_CONFIRM)
        for _ in self.loop(timeout=(12, 20)):
            if self.appear(POPUP_CONFIRM):
                text = ''.join(r.ocr_text for r in OCR_RELEASE_DIALOG.detect_and_ocr(self.device.image))
                if not release_dialog_plain(text):
                    logger.warning(f'KiboBox: not the plain question of a release, cancelled: {text}')
                    return False
                if self.handle_popup_confirm():
                    confirmed = True
                continue
            if self.handle_reward():
                continue
            if confirmed:
                if not kibo_read_release_count(self.device.image):
                    return True
                continue
            self.click_interval(KIBO_RELEASE_CONFIRM, interval=60)
        return confirmed

    def box_safe_release(
        self,
        candidates: list[tuple[int, int, KiboRecord]],
        *,
        policy: BoxReleasePolicy | None = None,
        dry_run: bool = True,
    ) -> int:
        """
        Release kibo of the box on screen:
        1. Every candidate is read again, any difference or protection keeps it.
        2. In the 放生 mode any status pill, lock or crown under or on its slot keeps it, and any question of the
           game about it.
        3. The game's own counter has to match, and only its plain question is confirmed. With `dry_run` (default)
           nothing is confirmed.

        Returns:
            int: Kibo gone from the box, counted on its slots

        Pages:
            in: page_kibo
            out: page_kibo
        """
        policy = policy or BoxReleasePolicy()
        verified = self.box_verify_release(candidates, policy)
        if not verified:
            return 0
        before = len(box_occupied_slots(self.device.image))
        confirmed = False
        selected = 0
        try:
            if not self.box_release_open():
                return 0
            for row, col, rec in verified:
                image = self.device.image
                pill = kibo_slot_release_status(image, row, col)
                if pill or kibo_slot_is_locked(image, row, col) or kibo_slot_has_crown(image, row, col):
                    logger.warning(f'KiboBox: slot ({row},{col}) {rec.species_name} stays: pill {pill!r}, or a badge')
                    continue
                if self.box_release_select(row, col, selected):
                    selected += 1
            count = kibo_read_release_count(self.device.image)
            if not selected or count != selected:
                logger.warning(f'KiboBox: release count {count}, selected {selected}, cancelling')
                return 0
            if dry_run:
                logger.info(f'KiboBox: dry run, {selected} kibo could go')
                return 0
            confirmed = self.box_release_confirm()
        finally:
            self.box_release_close()
        if not confirmed:
            return 0
        released = max(before - len(box_occupied_slots(self.device.image)), 0)
        if released != selected:
            logger.warning(f'KiboBox: {selected} kibo selected, {released} gone from the box')
        else:
            logger.info(f'KiboBox: released {released} kibo')
        return released

    def box_index(self) -> int | None:
        """
        Returns:
            int | None: Number of the box on screen, 1 to PET_BOX_MAX, None if unreadable
        """
        index = OCR_KIBO_BOX_INDEX.ocr_single_line(self.device.image)
        return index if 1 <= index <= PET_BOX_MAX else None

    def box_index_still(self) -> int | None:
        """
        The number of the box once two screenshots in a row show the same on a title that stands still. The page fades
        in after it is recognised, 01 was read as 2 meanwhile and the arrow turned box 1 away.

        Returns:
            int | None: None if it is not to be read
        """
        x1, y1, x2, y2 = KIBO_BOX_TITLE_AREA
        before, seen = None, None
        for _ in self.loop(timeout=(4, 8)):
            title = self.device.image[y1:y2, x1:x2].astype(int)
            index = self.box_index()
            # a title at rest: 0.8 at most, another box 9 and more
            if index is not None and index == seen and float(np.abs(title - before).mean()) < 2:
                return index
            before, seen = title, index
        return None

    def box_turn(self, button, index: int | None) -> int | None:
        """
        Turn to the next or previous box.

        Args:
            button: KIBO_BOX_NEXT or KIBO_BOX_PREV
            index: Number of the box on screen

        Returns:
            int | None: Number of the box turned to, None if the arrow did not turn (first / last box)

        Pages:
            in: page_kibo
            out: page_kibo
        """
        self.interval_clear(button)
        for _ in self.loop(timeout=(4, 8)):
            now = self.box_index()
            if now is not None and now != index:
                now = self.box_index_still()
            if now is not None and now != index:
                # A look through all boxes is that many clicks of one arrow, each one turned a box
                self.device.click_record_remove(button)
                return now
            if self.click_interval(button, interval=1.5):
                continue
        logger.info(f'KiboBox: {button} stays on box {index}')
        return None

    def box_goto_first(self):
        """
        Pages:
            in: page_kibo
            out: page_kibo, box 01 (or the first box the arrows reach)
        """
        index = self.box_index_still()
        for _ in range(PET_BOX_MAX):
            if index == 1:
                return
            turned = self.box_turn(KIBO_BOX_PREV, index)
            if turned is None:
                return
            index = turned

    def box_fill_scan(self) -> dict[int, int]:
        """
        Count the kibo of every box: one look at a box, the arrow to the next one, until the boxes go round to
        the first one again or the arrow stops.

        Returns:
            dict[int, int]: Box number -> kibo in it

        Pages:
            in: page_kibo
            out: page_kibo, the box after the last one counted
        """
        self.box_goto_first()
        index = self.box_index_still() or 1
        fill = {}
        for _ in range(PET_BOX_MAX):
            if index in fill:
                break
            fill[index] = len(box_occupied_slots(self.device.image))
            turned = self.box_turn(KIBO_BOX_NEXT, index)
            if turned is None:
                break
            index = turned
        logger.attr('KiboBoxFill', fill)
        return fill
