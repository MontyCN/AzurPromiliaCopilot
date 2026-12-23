"""
What the Planner reads on the screen: the planned characters on 角色 (level, HP, kibo, 星赐, 装备, 灵子).
"""
from functools import lru_cache

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.grow.character.asset import CHARACTER_CHECK, EQUIP_TAB_ON
from assets.grow.gear.asset import STAR_RANK_1, STAR_RANK_2, STAR_RANK_3, STAR_RANK_4, STAR_RANK_5, STAR_TAB_ON
from assets.grow.soul.asset import SOUL_REPLACE_CHECK
from assets.planner.asset import (
    REPLACE_TAB_BOTTOM,
    REPLACE_TAB_HAND,
    REPLACE_TAB_HEAD,
    REPLACE_TAB_SOUL,
    REPLACE_TAB_TOP,
    REPLACE_TAB_WEAPON,
    REPLACE_UNEQUIP,
)
from module.base.button import ClickButton, get_button
from module.ocr.ocr import Ocr, to_halfwidth
from module.ui.draggable_list import DragList
from tasks.combat.keywords import CharacterKit
from tasks.grow.character import OCR_CHAR_EXP, OCR_CHAR_LEVEL, ROSTER_VISIBLE, ROSTER_X, roster_selected
from tasks.grow.gear import STAR_TAB, GrowGear
from tasks.grow.keywords import Gear, GearQuality, TalentRune
from tasks.grow.soul import EQUIP_TAB, SOUL_SLOT
from tasks.item.icon import ItemIcon
from tasks.item.keywords import Item
from tasks.planner.model import AVATAR, CharacterState, GearState, SoulState, StarState


# Characters of the name font OCR reads as others: 芃芃 reads '梵凡' / '梵芃' (12-18 live, cloud_web); no other name
# has 梵 or 凡
OCR_NAME_REPLACE = (('梵', '芃'), ('凡', '芃'))


def match_non_avatar_kit(text: str):
    """
    Match `OCR_CHAR_NAME` text on `page_character` (`详情`) to a non-protagonist `CharacterKit`,
    tolerating single-character H.264/CloudWeb OCR slips on 3+ character names (e.g. '涂山小王' -> '涂山小玉',
    '西芙莉推' -> '西芙莉雅') so gacha characters are never misclassified as `星临者` (`AVATAR`).
    """
    cleaned = to_halfwidth(text or '').strip()
    if not cleaned:
        return None
    for wrong, right in OCR_NAME_REPLACE:
        cleaned = cleaned.replace(wrong, right)
    kit = CharacterKit.find_or_none(cleaned)
    if kit is not None:
        return None if kit.cn == AVATAR else kit
    if len(cleaned) >= 3:
        best = None
        for cand in CharacterKit.all():
            if cand.cn == AVATAR or len(cand.cn) != len(cleaned):
                continue
            diffs = sum(1 for a, b in zip(cleaned, cand.cn) if a != b)
            if diffs == 1:
                if best is not None and best.id != cand.id:
                    return None
                best = cand
        if best is not None:
            return best
    return None


class OcrCharacterName(Ocr):
    """
    The name of the selected character on 详情, as its CharacterKit. The avatar's name there is the player's own:
    the text never leaves this class (the log shows the result), a name of no character is the avatar.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.has_text = False
        # The name of nobody, but half of it or more is that of a character: a misread or the avatar, not known which
        self.like_kit = False

    def after_process(self, result):
        # Never log raw text here so the player's avatar name stays out of logs
        return to_halfwidth(result).strip()

    def format_result(self, result):
        """
        Returns:
            CharacterKit | None: None for the avatar
        """
        self.has_text = bool(result)
        kit = match_non_avatar_kit(result)
        self.like_kit = kit is None and any(
            2 * sum(a == b for a, b in zip(result, k.cn)) >= len(k.cn) for k in CharacterKit.all()
            if k.cn != AVATAR and len(k.cn) == len(result))
        return kit


# The big name right of the character, "末音"; the avatar's shows the player's name
OCR_CHAR_NAME = OcrCharacterName((950, 130, 1125, 180), name='OCR_CHAR_NAME')
# Left-hand scrollable portrait column on 角色
ROSTER_LIST = DragList('ROSTER_LIST', area=(28, 110, 108, 635), direction='down', drag_vector=(0.45, 0.55))


def find_roster_ys(image):
    """
    Locate visible circular portrait Y centers on the left roster column at any scroll offset.

    Returns:
        list[int]: Portrait Y centers inside the unclipped band [125, 630]
    """
    gray = cv2.cvtColor(image[:, 40:96], cv2.COLOR_RGB2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    g2 = np.hypot(gx, gy)
    yy, xx = np.ogrid[:60, :56]
    dist = np.hypot(yy - 29.5, xx - 27.5)
    ring = ((dist >= 24) & (dist <= 29)).astype(np.float32)
    resp = cv2.matchTemplate(g2[100:655], ring, cv2.TM_CCOEFF_NORMED)[:, 0]
    best_phase = max(range(80), key=lambda p: float(resp[p::80].mean()))
    return [int(round(100 + 29.5 + idx))
            for idx in range(best_phase, len(resp), 80)
            if 125 <= round(100 + 29.5 + idx) <= 630]


class PlannerScan(GrowGear):
    # The 灵子 equip_peek() read last, ((level, cap, exp, exp to the next level), Soul)
    soul_worn = None

    def _wait_detail_after_select(self, level, exp):
        # The name, HP, and kibo level fade in after selecting a portrait: two equal reads once ready
        last, now = None, None
        stable = Timer(0.5, count=2).start()
        wait_text = Timer(2, count=3).start()
        for _ in self.loop(timeout=6):
            now = (self.character_name(), self.character_stats_read().hp, self.character_kibo_level())
            ready = now[1] > 0 and (now[0] != AVATAR or OCR_CHAR_NAME.has_text or wait_text.reached())
            if not ready or now != last:
                last = now
                stable.reset()
                continue
            if stable.reached():
                break
        return (level, exp) + now

    def character_name(self):
        """
        Returns:
            str: CharacterKit cn of the selected character, AVATAR for the avatar

        Pages:
            in: page_character, tab 详情
        """
        kit = OCR_CHAR_NAME.ocr_single_line(self.device.image)
        return kit.cn if kit is not None else AVATAR

    def character_detail(self, row):
        """
        Select a character on the unscrolled roster and read 详情.

        Args:
            row (int): Roster row from the top

        Returns:
            tuple[int, int, str, int, int]: (level, exp, name, HP, kibo level), level 0 if the row has no character

        Pages:
            in: Any
            out: page_character, tab 详情, the character selected
        """
        self.character_enter()
        level, exp, _ = self.character_select(row)
        if not level:
            return 0, 0, '', 0, 0
        detail = self._wait_detail_after_select(level, exp)
        # Its texts are in, the next tab of it needs no second look
        self.character_shown = row if roster_selected(self.device.image) == row else None
        return detail

    def character_detail_at(self, y):
        """
        Click a portrait at pixel Y on the current (possibly scrolled) roster and read 详情.

        Pages:
            in: page_character, tab 详情
            out: page_character, tab 详情, that character selected
        """
        button = ClickButton((ROSTER_X - 25, y - 25, ROSTER_X + 25, y + 25), name=f'ROSTER_Y_{y}')
        self.device.click(button)
        self.character_shown = None
        last, now = None, None
        stable = Timer(0.5, count=2).start()
        for _ in self.loop(timeout=6):
            level = OCR_CHAR_LEVEL.ocr_single_line(self.device.image)
            exp, _, total = OCR_CHAR_EXP.ocr_single_line(self.device.image)
            now = (level, exp, total)
            if now != last:
                last = now
                stable.reset()
                continue
            if level > 0 and stable.reached():
                break
        if not now or not now[0]:
            return 0, 0, '', 0, 0
        return self._wait_detail_after_select(now[0], now[1])

    def _character_tab(self, check_asset, tab_button):
        for _ in self.loop(timeout=15):
            if self.appear(check_asset):
                return True
            if self.appear(CHARACTER_CHECK) and self.get_interval_timer(tab_button, interval=2).reached():
                self.device.click(tab_button)
                self.interval_reset(tab_button, interval=2)
        return False

    def star_peek(self):
        """
        Switch the currently selected character to 星赐 and read its rank and slotted state.

        Returns:
            StarState | None:

        Pages:
            in: page_character (the target character already selected)
            out: page_character, tab 星赐
        """
        if not self._character_tab(STAR_TAB_ON, STAR_TAB):
            return None
        last_key, last_raw = None, None
        self.star_names.clear()
        stable = Timer(0.5, count=2).start()
        wait_runes = Timer(2.5, count=4).start()
        for _ in self.loop(timeout=6):
            now = self.star_read()
            rank, runes = now
            key = star_key(rank, runes)
            resolved = sum(1 for rid in key[1] if rid)
            ready = rank > 0 and (resolved == len(STAR_RUNES) or wait_runes.reached())
            if not ready or key != last_key:
                last_key, last_raw = key, now
                stable.reset()
                continue
            last_raw = now
            if stable.reached():
                break
        if not last_raw or not last_raw[0]:
            return None
        return parse_star_state(last_raw[0], last_raw[1])

    def equip_peek(self):
        """
        Open 装备 -> 装备替换 on the currently selected character, read its 灵子 and 5 gear slots via the left
        sidebar tabs, and leave back to page_character once.

        Returns:
            tuple[SoulState | None, tuple[GearState, ...]]:

        Pages:
            in: page_character (the target character already selected)
            out: page_character
        """
        # Of this character only, also where the page does not open
        self.soul_worn = None
        if not self._character_tab(EQUIP_TAB_ON, EQUIP_TAB):
            return None, ()
        for _ in self.loop(timeout=10):
            if self.appear(SOUL_REPLACE_CHECK):
                break
            if self.appear(EQUIP_TAB_ON) and self.get_interval_timer(SOUL_SLOT, interval=2).reached():
                self.device.click(SOUL_SLOT)
                self.interval_reset(SOUL_SLOT, interval=2)
        else:
            return None, ()

        # Tab 0: 灵子; check bottom-right 卸下 button to avoid attributing an unequipped preview 灵子
        last, now = None, None
        stable = Timer(0.4, count=2).start()
        for _ in self.loop(timeout=6):
            if self.replace_tab_read() != REPLACE_TAB_LABELS[0][1]:
                continue
            now = (self.soul_replace_read(), self.replace_is_equipped())
            if now != last:
                last = now
                stable.reset()
                continue
            if (now[0][0] or not now[1]) and stable.reached():
                break
        soul = None
        if now and now[1] and now[0][0]:
            soul_level, cap, soul_exp, _ = now[0]
            keyword = self.soul_replace_name()
            if keyword is not None:
                self.soul_worn = now[0], keyword
            soul = SoulState(soul=keyword.id if keyword is not None else 0, level=soul_level, exp=soul_exp, cap=cap)

        gear_list = []
        for slot, label in REPLACE_TAB_LABELS[1:]:
            tab_btn = replace_tab_button(slot)
            for _ in self.loop(timeout=6):
                if self.replace_tab_read() == label:
                    break
                if self.appear(SOUL_REPLACE_CHECK) and self.get_interval_timer(tab_btn, interval=1.5).reached():
                    self.device.click(tab_btn)
                    self.interval_reset(tab_btn, interval=1.5)
            else:
                continue
            last_g, now_g = None, None
            stable_g = Timer(0.4, count=2).start()
            for _ in self.loop(timeout=4):
                now_g = (self.gear_title_read(), self.gear_quality_read(), self.replace_is_equipped())
                if now_g != last_g:
                    last_g = now_g
                    stable_g.reset()
                    continue
                if stable_g.reached():
                    break
            if now_g and now_g[2]:
                (gname, glv), quality, _ = now_g
                gkw = resolve_gear(gname)
                if gkw is not None:
                    gear_list.append(GearState(slot=slot, gear=gkw.id, level=glv,
                                               quality=quality.id if quality is not None else 0))

        self.gear_leave()
        return soul, tuple(gear_list)

    def planner_current(self, level, exp, name, hp, kibo, row=-1):
        """Read 星赐, 灵子 and 装备 on the currently selected character and build its CharacterState."""
        star = self.star_peek()
        soul, gear = self.equip_peek()
        state = CharacterState(name=name, level=level, exp=exp, kibo=kibo, soul=soul, star=star, gear=gear,
                               hp=hp, row=row)
        logger.attr('PlannerCharacter', state)
        return state

    def planner_character(self, row):
        """
        Read a character of the roster: its level, name, HP, kibo, 星赐, 灵子 and 装备.

        Args:
            row (int): Roster row from the top

        Returns:
            CharacterState | None: None if the row has no character

        Pages:
            in: Any
            out: page_character
        """
        level, exp, name, hp, kibo = self.character_detail(row)
        if not level:
            return None
        return self.planner_current(level, exp, name, hp, kibo, row=row)

    def planner_team(self):
        """
        Returns:
            list[CharacterState]: The members of the current team, in the order of their slots

        Pages:
            in: Any
            out: page_character
        """
        self.character_enter()
        states = []
        for row in self.roster_team_rows():
            state = self.planner_character(row)
            if state is not None:
                states.append(state)
        return states

    @cached_property
    def star_names(self):
        """
        Returns:
            dict[int, tuple[str, ItemIcon]]: Rune slot -> the name read there and its icon, as long as that icon shows
        """
        return {}

    def star_rank_read(self):
        """
        The numerals I to V by their shape: read as text, II was I two times out of three. The later ones have no
        template yet.

        Returns:
            int: 临阶度, 0 if unreadable

        Pages:
            in: page_character, tab 星赐
        """
        image = self.device.image
        found = [(get_button(asset).match_template_white(image, search=STAR_RANK_SEARCH).similarity, rank)
                 for rank, asset in enumerate(STAR_RANKS_WHITE, start=1)]
        similarity, rank = max(found)
        if similarity >= STAR_RANK_SIMILARITY:
            logger.attr('StarRank', rank)
            return rank
        rank = parse_roman(OCR_STAR_RANK.ocr_single_line(image))
        return rank if rank > len(STAR_RANKS_WHITE) else 0

    def star_rune_read(self, index):
        """
        A rune that is not given is drawn half transparent. Its name is read once, then its icon shows that it is still
        there.

        Args:
            index (int): Of STAR_RUNES

        Returns:
            tuple[str, str]: State and name, see star_read()
        """
        image = self.device.image
        state, name, center = STAR_RUNES[index]
        text, icon = self.star_names.pop(index, ('', None))
        if icon is not None:
            similarity, opacity = icon.opacity(image, center, SCALE_STAR_RUNE)
        else:
            similarity, opacity = 0., 0.
        if similarity < STAR_RUNE_SIMILARITY:
            text = Ocr(name, name='StarRuneName').ocr_single_line(image)
            icon = star_rune_icon(text)
            if icon is not None:
                similarity, opacity = icon.opacity(image, center, SCALE_STAR_RUNE)
        if similarity < STAR_RUNE_SIMILARITY:
            return Ocr(state, name='StarRuneState').ocr_single_line(image), text
        self.star_names[index] = text, icon
        return '' if opacity >= STAR_RUNE_GIVEN else STAR_OPEN, text

    def star_read(self):
        """
        Returns:
            tuple[int, list[tuple[str, str]]]: The 临阶度 (0 if unreadable) and the (state, name) of its five runes,
                a character of STAR_OPEN in the state of one that is not given

        Pages:
            in: page_character, tab 星赐
        """
        rank = self.star_rank_read()
        if not rank:
            # Still coming up
            return 0, [('', '')] * len(STAR_RUNES)
        return rank, [self.star_rune_read(index) for index in range(len(STAR_RUNES))]

    def gear_title_read(self):
        """
        Returns:
            tuple[str, int]: Resolved name and level of the piece on 装备替换

        Pages:
            in: 装备替换 of a piece of gear
        """
        name, level = parse_gear_title(OCR_GEAR_TITLE.ocr_single_line(self.device.image))
        kw = resolve_gear(name)
        return (kw.cn if kw is not None else name), level

    def gear_quality_read(self):
        """
        Returns:
            GearQuality | None: 品阶 of the piece on 装备替换 (新手 .. 传奇)

        Pages:
            in: 装备替换 of a piece of gear
        """
        text = OCR_GEAR_QUALITY.ocr_single_line(self.device.image)
        return GearQuality.find_or_none(text) if text else None

    def replace_tab_read(self):
        """Active left-panel header on 装备替换 ('灵子', '武器', '上装', '下装', '头饰', '手饰')."""
        for asset, label in REPLACE_TAB_ASSETS:
            if self.appear(asset):
                return label
        return ''

    def replace_is_equipped(self):
        """True when the selected piece on 装备替换 shows 卸下 (currently equipped on this character)."""
        return self.appear(REPLACE_UNEQUIP)

    def planner_find(self, name, names):
        """
        Look up a character on the unscrolled visible roster rows by its name.

        Args:
            name (str): CharacterKit cn, AVATAR for the avatar
            names (dict[int, str]): Names of the roster rows already looked at, filled on the way

        Returns:
            int | None: Its roster row (0..ROSTER_VISIBLE-1), None if not in the top rows
        """
        for row, known in names.items():
            if known == name:
                return row
        for row in range(ROSTER_VISIBLE):
            if row in names:
                continue
            level, _, known, _, _ = self.character_detail(row)
            if not level:
                break
            names[row] = known
            if known == name:
                return row
        return None

    def planner_find_character(self, name, names, reset_scroll=False):
        """
        Find a character anywhere on the roster (scrolling beyond row 7 if needed) and read all of its state while
        it is selected.

        Returns:
            tuple[CharacterState | None, bool]: (state, roster_was_scrolled)
        """
        if name in names.values():
            if reset_scroll:
                self.character_enter()
                ROSTER_LIST.drag_to_start(self)
            row = next(r for r, known in names.items() if known == name)
            return self.planner_character(row), False

        if reset_scroll:
            self.character_enter()
            ROSTER_LIST.drag_to_start(self)

        for row in range(ROSTER_VISIBLE):
            if row in names:
                continue
            level, exp, known, hp, kibo = self.character_detail(row)
            if not level:
                logger.warning(f'{name} not found on the roster')
                return None, False
            names[row] = known
            if known == name:
                return self.planner_current(level, exp, known, hp, kibo, row=row), False

        self.character_enter()
        for _ in self.loop(timeout=45):
            if not ROSTER_LIST.drag(self):
                break
            for y in find_roster_ys(self.device.image):
                level, exp, known, hp, kibo = self.character_detail_at(y)
                if not level:
                    continue
                if known == name:
                    return self.planner_current(level, exp, known, hp, kibo, row=-1), True
        logger.warning(f'{name} not found on the roster')
        return None, True


"""
Gear and 星赐 of a character
"""

# 装备替换 of a piece of gear: its name and level "卓行先锋之戒+0" (x >= 995 skips the left arch line) and 品阶 pill
OCR_GEAR_TITLE = Ocr((995, 120, 1195, 160), name='OCR_GEAR_TITLE')
OCR_GEAR_QUALITY = Ocr((1065, 220, 1170, 252), name='OCR_GEAR_QUALITY')
REPLACE_TAB_LABELS = ((0, '灵子'), (1, '武器'), (2, '上装'), (3, '下装'), (4, '头饰'), (5, '手饰'))
REPLACE_TAB_ASSETS = (
    (REPLACE_TAB_SOUL, '灵子'),
    (REPLACE_TAB_WEAPON, '武器'),
    (REPLACE_TAB_TOP, '上装'),
    (REPLACE_TAB_BOTTOM, '下装'),
    (REPLACE_TAB_HEAD, '头饰'),
    (REPLACE_TAB_HAND, '手饰'),
)
REPLACE_TAB_Y = 177
REPLACE_TAB_PITCH = 87.2
# The tab 星赐: the current 临阶度 over the runes, "III". The right numeral has 0.93 and more, the next best one 0.6
STAR_RANKS_WHITE = (STAR_RANK_1, STAR_RANK_2, STAR_RANK_3, STAR_RANK_4, STAR_RANK_5)
STAR_RANK_SEARCH = (868, 71, 952, 117)
STAR_RANK_SIMILARITY = 0.85
OCR_STAR_RANK = Ocr((860, 70, 965, 128), name='OCR_STAR_RANK')
# The five runes of the rank: (state "可赐予" / "未赐予", name "狼神之影·烁", center of the icon), the same places on
# every rank
STAR_RUNES = (
    ((735, 245, 800, 265), (680, 335, 790, 357), (727, 289)),
    ((920, 215, 985, 235), (860, 305, 970, 332), (912, 262)),
    ((820, 342, 885, 362), (760, 435, 870, 458), (813, 385)),
    ((1085, 278, 1150, 298), (1030, 368, 1140, 392), (1078, 318)),
    ((1008, 398, 1073, 418), (950, 490, 1060, 515), (1000, 440)),
)
SCALE_STAR_RUNE = 0.305
# The icon of the name read has 0.64 and more, another one up to 0.4
STAR_RUNE_SIMILARITY = 0.55
# A rune given has 0.8 to 1.05, one not given 0.3 to 0.5
STAR_RUNE_GIVEN = 0.65
# Screen slot index i -> TalentRank.runes index (verified across 涂山小玉 V, 末音 IV, 星临者 III/IV)
STAR_TABLE_ORDER = (0, 2, 1, 4, 3)
ROMAN_VALUES = {'I': 1, 'V': 5, 'X': 10}


def replace_tab_button(index):
    y = REPLACE_TAB_Y + REPLACE_TAB_PITCH * index
    return ClickButton((32, int(y - 28), 72, int(y + 28)), name=f'REPLACE_TAB_{index}')


def resolve_gear(name):
    """Resolve a gear title string (stripping at most 1 stray crest-line prefix char) to a Gear keyword."""
    if not name:
        return None
    kw = Gear.find_or_none(name)
    if kw is None and len(name) > 1:
        kw = Gear.find_or_none(name[1:])
    return kw or Gear.find_ocr(name)


# A rune that is not slotted says 可赐予 / 未赐予, JP 授与可能 / 未授与; one character of it read is enough
STAR_OPEN = '赐予授与'


@lru_cache(maxsize=None)
def star_rune_icon(name):
    """
    Args:
        name (str): As read

    Returns:
        ItemIcon | None:
    """
    rune = TalentRune.find_ocr(name) if name else None
    item = Item.find_or_none(rune.item) if rune is not None else None
    return ItemIcon(item) if item is not None and item.icon_file else None


def star_key(rank, runes):
    """Canonical key for `star_peek()` so equivalent OCR/spark noise on rune names or slotted circles stabilizes."""
    rune_ids = tuple(getattr(TalentRune.find_ocr(name), 'id', 0) if name else 0 for _, name in runes)
    return rank, rune_ids, parse_star_state(rank, runes).slotted


def parse_star_state(rank, runes):
    """
    Convert raw `(rank, [(state, name), ...])` from `star_read()` into a `StarState` with `slotted` in
    `TalentRank.runes` table order.
    """
    screen_slotted = [not any(char in state for char in STAR_OPEN) for state, _ in runes]
    table_slotted = tuple(screen_slotted[STAR_TABLE_ORDER[idx]] for idx in range(len(STAR_RUNES)))
    return StarState(rank=rank, slotted=table_slotted)


def parse_gear_title(text):
    """
    Args:
        text (str): '卓行先锋之戒+0'

    Returns:
        tuple[str, int]: ('卓行先锋之戒', 0), the level 0 if there is none
    """
    name, plus, level = text.replace(' ', '').rpartition('+')
    if not plus:
        return text.strip(), 0
    digits = ''.join(c for c in level if c.isdigit())
    return name, int(digits) if digits else 0


def parse_roman(text):
    """
    Args:
        text (str): 'III', 'IV', 'XII', the full-width Ⅳ too

    Returns:
        int: The number, 0 if it is none
    """
    import unicodedata
    text = unicodedata.normalize('NFKC', text).upper().replace('L', 'I').replace('1', 'I').replace('|', 'I')
    letters = [ROMAN_VALUES[c] for c in text if c in ROMAN_VALUES]
    total = 0
    for index, value in enumerate(letters):
        if index + 1 < len(letters) and value < letters[index + 1]:
            total -= value
        else:
            total += value
    return max(total, 0)
