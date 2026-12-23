"""
编队配置: fills the squads of 编队 from the roster and the game data (tasks/tool/team_plan.py).

Everything happens in 快捷编队, the editor of the page 编队:
- the cards below show the owned characters, by name (显示名字 on) or by level (off)
- the slot badge (1 / 2 / 3) on a card tells which slot of the squad it fills
- nothing is saved until 确认编队; leaving with the X keeps the squad as it was
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import cv2
import numpy as np
from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.battle_pass.asset import MENU_GOTO_TEAM
from assets.team.asset import (
    BADGE_1,
    BADGE_2,
    BADGE_3,
    KIBO_PICK_CHECK,
    NAME_TOGGLE_OFF,
    NAME_TOGGLE_ON,
    QUICK_TEAM_BUTTON,
    QUICK_TEAM_BUTTON_2,
    QUICK_TEAM_CHECK,
    QUICK_TEAM_CLOSE,
    QUICK_TEAM_CONFIRM,
    SQUAD_LIST_BUTTON,
    SQUAD_ACTIVATE,
    SQUAD_LIST_CHECK,
    SQUAD_SHOWN_MARK,
)
from module.base.button import ClickButton, get_button
from module.base.private import learn_name
from module.base.frames import debug_frames, save_frame
from module.config.config_file import ConfigFile
from module.ocr.ocr import Ocr
from tasks.combat import squad_record
from tasks.base.page import page_main, page_menu, page_team
from tasks.map.world.world import World
from tasks.combat.keywords import CharacterKit
from tasks.planner.model import AVATAR
from tasks.planner.scan import match_non_avatar_kit
from tasks.tool import team_picker
from tasks.tool.team_guide import Owned, explain, guide_assign, guide_targets
from tasks.tool.team_kibo import kibo_assign, prefer_kibo
from tasks.tool.team_plan import (
    SQUAD_SIZE, average_level, combat_squad, later_squads, plan_squads, strongest_squad)

# The cards of 快捷编队: 10 columns, 2 rows (more rows below when the roster grows)
CARD_COLS = 10
CARD_ROWS = 2
CARD_X0 = 145
CARD_DX = 110
CARD_Y = (325, 440)
CARD_ROW_DY = 115
# The three slots on top
SLOT_X = (443, 643, 843)
SLOT_Y = 150
# Presets of the squad list, top to bottom
PRESET_Y = (190, 342, 494, 646)
# Where a squad of the list is tapped: the cards of row 4 sit on the list's bottom edge and a tap there does not
# switch (12-18 live, squad 2 stayed on show), its title row 第四小队 does
PRESET_TAP_Y = (190, 342, 494, 598)
PRESET_X = 280
# The scene on the right of the list, a tap there closes it
LIST_BLANK = ClickButton((880, 340, 920, 380), name='TEAM_LIST_BLANK')
# The yellow tick of the squad on show sits this far above the middle of its row
SHOWN_MARK_DY = 49


class CardOcr(Ocr):
    """
    The card of the protagonist has the nickname of the player: a level is logged here, a name by team_cards_read()
    once it is known whose it is
    """

    def _log(self, result, start_time):
        if re.fullmatch(r'(?i)lv\s*\.?\s*\d+', result.strip()):
            super()._log(result, start_time)


# One OCR box per card, a tight single line: names and "Lv.67" read well that way, the strip of a whole row
# drops the two-character names
OCR_TEAM_CELLS = [
    [
        CardOcr((CARD_X0 + c * CARD_DX - 45, CARD_Y[r] + 27, CARD_X0 + c * CARD_DX + 45, CARD_Y[r] + 51),
                name=f'OCR_TEAM_CELL_{r}_{c}')
        for c in range(CARD_COLS)
    ]
    for r in range(CARD_ROWS)
]
# One kibo serves in several presets of the squad list at once (KiboSkill 12-19 live; the list shows the kibo of
# every squad and a tap takes it without asking, 12-21), see plan_all
KIBO_SHARE = True
# Kibo on the leveling queue at most (team.json kibo_targets): raising one costs a lot of kibo EXP
QUEUE_MAX = 3
# Backups of the squads' kibo kept in config/<name>.team_backup.json
BACKUP_KEEP = 5
# Landing: mean pixel change of the small scene between frames that counts as standing still, and how many in a row
LAND_STILL = 1.5
LAND_STILL_FRAMES = 5

# The kibo beside each slot portrait opens the list of the kibo houses: 3 rows of 10, the name under each,
# 家园中 instead of the name for a kibo at work in the homestead, arrows to the other houses
KIBO_ICON_X = (503, 710, 910)
KIBO_ICON_Y = 190
KIBO_CELL_X0 = 145
KIBO_CELL_DX = 110
KIBO_CELL_Y = (412, 520, 630)
# Houses of 奇波小屋 at most, the last one is told by its missing arrow (20 in 1.0, 80 are announced for 1.1)
KIBO_PAGE_MAX = 99
# A turn of the house that does not show a new number is tapped again this many times, waiting this long each
KIBO_FLIP_TRIES = 3
KIBO_FLIP_WAIT = 2.0
# Scenery on the left, nothing to tap there
KIBO_CARD_CLOSE = ClickButton((60, 230, 110, 270), name='TEAM_KIBO_CARD_CLOSE')
KIBO_NEXT = ClickButton((1198, 380, 1238, 424), name='TEAM_KIBO_NEXT')
KIBO_PREV = ClickButton((42, 380, 82, 424), name='TEAM_KIBO_PREV')
# White px of an arrow, houses 1-20 on 12-21: the brightest px is 255 with an arrow and 166 without
KIBO_ARROW_WHITE = 240
KIBO_ARROW_PX = 20
OCR_KIBO_HOUSE = Ocr((575, 290, 722, 316), name='OCR_KIBO_HOUSE')
OCR_KIBO_CELLS = [
    [
        Ocr((KIBO_CELL_X0 + c * KIBO_CELL_DX - 50, KIBO_CELL_Y[r] - 12, KIBO_CELL_X0 + c * KIBO_CELL_DX + 50,
             KIBO_CELL_Y[r] + 12), name=f'OCR_KIBO_CELL_{r}_{c}')
        for c in range(10)
    ]
    for r in range(3)
]


@dataclass
class Card:
    row: int
    col: int
    name: str
    level: int = 0
    slot: int = 0

    @property
    def x(self) -> int:
        return CARD_X0 + self.col * CARD_DX

    @property
    def y(self) -> int:
        return CARD_Y[0] + self.row * CARD_ROW_DY

    @property
    def button(self) -> ClickButton:
        return ClickButton((self.x - 35, self.y - 45, self.x + 35, self.y + 45), name=f'TEAM_CARD_{self.name}')


def team_file(config_name: str) -> ConfigFile:
    return ConfigFile(config_name, 'team')


def combat_slot(squads: int) -> int:
    """The combat preset takes the first squad of the list after the growth squads TeamSet fills."""
    return min(max(int(squads), 1) + 1, len(PRESET_Y))


def combat_pending(config_name: str) -> int:
    """The squad to make active again when the combat preset was switched in and not back yet, 0 for none."""
    combat = team_file(config_name).load().get('combat') or {}
    return int(combat.get('restore') or 0)


def planned_levels(state: dict, index: int) -> List[int]:
    """Levels of growth squad `index` as TeamSet planned it, from the roster last read, [] for another squad."""
    planned = state.get('planned') or []
    roster = state.get('roster') or {}
    if 1 <= index <= len(planned):
        return [int(roster.get(n, 0)) for n in planned[index - 1] if roster.get(n)]
    return []


def backup_file(config_name: str) -> ConfigFile:
    return ConfigFile(config_name, 'team_backup')


def backup_write(config_name: str, squads: Dict[int, dict], now: Optional[int] = None) -> dict:
    """
    Keep the kibo of every squad before TeamSet changes any (config/<name>.team_backup.json): the newest backup is
    what TeamSet.Action restore puts back, the older ones stay for a look (BACKUP_KEEP of them).

    Args:
        squads: squad number -> {'names': [member per slot], 'kibo': [[name, level] per slot]}

    Returns:
        dict: the backup written
    """
    f = backup_file(config_name)
    data = f.load()
    entry = {'time': int(now if now is not None else time.time()),
             'squads': {str(i): squads[i] for i in sorted(squads)}}
    history = (data.get('history') or [])[-(BACKUP_KEEP - 1):] + [entry]
    f.save({'history': history})
    return entry


def backup_last(config_name: str) -> dict:
    """The newest backup, {} if none"""
    history = backup_file(config_name).load().get('history') or []
    return history[-1] if history else {}


def squad_order(squads: Sequence[int], active: int, combat: dict) -> List[int]:
    """
    The order squads choose their kibo in, each from what the earlier ones left: the player's main squad first (the
    active one, or the one the combat preset goes back to while it is switched in), then the combat preset, then
    the others by number.
    """
    slot = int(combat.get('slot') or 0)
    main = int(combat.get('restore') or 0) if active and active == slot else active
    order = [s for s in (main, slot) if s in squads]
    order = list(dict.fromkeys(order))
    return order + [s for s in sorted(squads) if s not in order]


def plan_all(squads: Dict[int, dict], pool: Sequence[Owned], order: Sequence[int], choose,
             held: Optional[Dict[int, set]] = None, share: bool = False,
             targets: Optional[Dict[int, Dict[str, Owned]]] = None,
             open_squads: Iterable[int] = ()) -> Dict[int, Dict[str, Optional[Owned]]]:
    """
    The kibo of every squad, in `order`. A squad chooses from the kibo no squad carries, its own ones and the ones
    the squads before it gave up; a kibo another squad still carries is never taken from it. With `share` (the game
    lets one kibo serve in several presets) a squad may also choose the kibo other squads carry, they keep them.

    Args:
        squads: squad number -> {'names': [...], 'levels': {name: level}}
        pool: every kibo that may be carried (the ones the squads carry now included)
        choose: (names, pool, levels, current) -> {member: Owned | None}, current: member -> the kibo it carries
        held: squad number -> keys of the kibo it carries now
        targets: filled with squad number -> {member: kibo to raise} (team_guide.guide_targets) when given
        open_squads: squads whose kibo the squads before them may take (the combat preset TeamSet fills itself
            gives way to the player's main squad, e.g. its 星云伊欧 once raised to the main squad's level)
    """
    open_squads = set(open_squads)
    held = held or {}
    taken = set()
    released = set()
    plan = {}
    for index in order:
        names = [n for n in squads[index]['names'] if n]
        if share:
            left = list(pool)
        else:
            others = set().union(*(keys for i, keys in held.items()
                                   if i != index and i not in plan and i not in open_squads)) if held else set()
            left = [k for k in pool if k.key not in taken and (k.key not in others or k.key in released)]
        current = squad_current(squads[index], pool)
        got = choose(names, left, squads[index].get('levels') or {}, current)
        plan[index] = got
        if targets is not None:
            queue = guide_targets(names, left, squads[index].get('levels') or {}, got)
            if queue:
                targets[index] = queue
        used = {k.key for k in got.values() if k is not None}
        taken |= used
        released |= (held.get(index) or set()) - used
    return plan


def squad_current(squad: dict, pool: Sequence[Owned]) -> Dict[str, Optional[Owned]]:
    """member -> the kibo of the scan it carries now (its slot's name and level), None for an empty slot"""
    out, used = {}, set()
    for member, (name, level) in zip(squad.get('names') or [], squad.get('kibo') or []):
        if not member:
            continue
        kibo = find_kept(pool, name, level, used) if name else None
        if kibo is not None and kibo.level == level:
            used.add(kibo.key)
            out[member] = kibo
        elif name:
            # carried but not found in the scan: kept unless a kibo of at least its level is chosen
            out[member] = Owned(0, 0, 0, name, level)
        else:
            out[member] = None
    return out


def squads_held(squads: Dict[int, dict], pool: Sequence[Owned]) -> Dict[int, set]:
    """squad number -> keys of the kibo it carries now, its slots (name, level) found in the scan"""
    held = {}
    for index, squad in squads.items():
        used = set()
        for name, level in squad.get('kibo') or []:
            kibo = find_kept(pool, name, level, used) if name else None
            if kibo is not None:
                used.add(kibo.key)
        held[index] = used
    return held


def find_kept(pool: Sequence[Owned], name: str, level: int, used: set) -> Optional[Owned]:
    """The kibo of a backup line in the scan: the same species, the same level if one has it, else the nearest"""
    same = [k for k in pool if k.name == name and k.key not in used]
    if not same:
        return None
    return min(same, key=lambda k: (abs(k.level - level), k.key))


def kibo_taken(state: dict, slot: int) -> List[str]:
    """Kibo the other squads hold (one entry per kibo), kept away from the combat preset so it takes none of theirs."""
    return [k for index, squad in (state.get('kibo') or {}).items() if str(index) != str(slot)
            for k in (squad or {}).values() if k]


def team_planned(config_name: str) -> bool:
    """If TeamSet (编队配置) planned the squads on this config, its squads and combat preset are APC's to set."""
    return bool(team_file(config_name).load().get('planned'))


def abyss_first_preset(config_name: str) -> int:
    """The preset of the first of 日渡尘影's two teams (TeamSet.team_two), the active squad then; 0 if not planned"""
    abyss = (team_file(config_name).load().get('combat') or {}).get('abyss') or {}
    first = abyss.get('first')
    return first if first in (1, 2, 3, 4) else 0


def later_members(config_name: str) -> List[str]:
    """
    Characters to raise for the better squads TeamSet named for later (team file 'later'), the first squad first,
    [] if it named none.
    """
    names = []
    for entry in team_file(config_name).load().get('later') or []:
        names += [n for n in entry.get('raise') or [] if n not in names]
    return names


def abyss_second_team(config_name: str, now=None) -> List[str]:
    """
    The second team of 日渡尘影's two (TeamSet.team_two) while 汐变圜影 is open to the account: Abyss entered it
    (team file combat.abyss.tide) and a rotation runs now. [] otherwise.
    """
    from tasks.abyss.keywords import AbyssRotation
    abyss = (team_file(config_name).load().get('combat') or {}).get('abyss') or {}
    names = abyss.get('names') or []
    if not abyss.get('tide') or len(names) < 2 or AbyssRotation.current(now) is None:
        return []
    return [n for n in names[1] if n]


def abyss_tide_open(config_name: str, rotation: int) -> None:
    """Remember that 汐变圜影 opened to the account (its rotation id), for the Planner's focus on the second team"""
    f = team_file(config_name)
    state = f.load()
    abyss = state.setdefault('combat', {}).setdefault('abyss', {})
    if abyss.get('tide') != rotation:
        abyss['tide'] = rotation
        f.save(state)


def character_name(name: str) -> str:
    """The CN name of a character typed in any language of the client, the roster is read as CN names"""
    kit = CharacterKit.find_or_none(name)
    return kit.cn if kit is not None else name


def custom_squads(lines: Sequence[Sequence[str]], roster: Dict[str, int], count: int,
                  exclude: Sequence[str] = ()) -> List[Tuple[str, ...]]:
    """
    The lineups the player typed, the squads left open planned from the characters no lineup takes.

    Args:
        lines: names of each lineup, [] for one left empty
        roster: owned character name -> level
        count: how many squads to fill
        exclude: names the plan never places, a typed lineup may
    """
    lines = [[character_name(n) for n in line] for line in lines]
    typed = {}
    for index, line in enumerate(lines[:count]):
        if not line:
            continue
        unknown = [n for n in line if n not in roster]
        if unknown or len(line) != SQUAD_SIZE or len(set(line)) != SQUAD_SIZE:
            reason = f'{unknown} not among the characters read' if unknown else f'not {SQUAD_SIZE} different names'
            logger.warning(f'Squad {index + 1} is planned automatically, its lineup {list(line)} has {reason}')
            continue
        typed[index] = tuple(line)
    taken = [n for squad in typed.values() for n in squad]
    planned = iter(plan_squads(roster, count - len(typed), exclude=[*exclude, *taken]))
    squads = [typed.get(index) or next(planned, None) for index in range(count)]
    # Squads are filled by their place in the list, so it ends at the first one that cannot be made
    return squads[:squads.index(None)] if None in squads else squads


def parse_names(text: str) -> List[str]:
    return [n.strip() for n in str(text or '').replace('，', ',').replace('、', ',').split(',') if n.strip()]


def resolve_card_names(texts: Sequence[str]) -> List[str]:
    """
    The character of each card text: exact, then one wrong character (the video stream turns 夏儿 into 复儿),
    then the one text of no character is the player's own avatar.

    Returns:
        list[str]: a kit name for each text, AVATAR for the avatar, '' for nothing
    """
    names = [''] * len(texts)
    taken = set()
    for i, text in enumerate(texts):
        kit = match_non_avatar_kit(text)
        if kit is not None and kit.cn not in taken:
            names[i] = kit.cn
            taken.add(kit.cn)
    for i, text in enumerate(texts):
        text = (text or '').strip()
        if names[i] or not text:
            continue
        best = []
        for kit in CharacterKit.all():
            if kit.cn == AVATAR or kit.cn in taken or len(kit.cn) != len(text):
                continue
            if sum(1 for a, b in zip(text, kit.cn) if a != b) <= 1:
                best.append(kit.cn)
        if len(best) == 1:
            names[i] = best[0]
            taken.add(best[0])
    rest = [i for i, text in enumerate(texts) if not names[i] and (text or '').strip()]
    # The avatar's card carries the player's nickname, often latin letters
    rest.sort(key=lambda i: 0 if any(ch.isascii() and ch.isalpha() for ch in texts[i]) else 1)
    if rest:
        names[rest[0]] = AVATAR
    return names


class TeamSet(World):
    """
    Pages:
        in: any
        out: page_main
    """

    # The game refuses 编队 in the air ("飞行中无法改变编队") and a task can end mid-flight
    LAND_TIMEOUT = 45.
    # Taps on 编队 of the menu that may go unanswered before giving up: the game refuses it in a fight and inside a
    # running challenge
    TEAM_OPEN_TRIES = 3

    def team_land(self) -> bool:
        """
        Come down from a flight and get off the mount: 编队 does not open while flying.

        Returns:
            bool: If the character is on foot

        Pages:
            in: any
            out: page_main
        """
        self.ui_ensure(page_main)
        self.device.screenshot()
        if self.is_flying():
            # The flying mount hovers over the ground and stays "flying" on the HUD: go down until the scene stops
            # moving, then get off it
            logger.info('Flying, landing first')
            last = None
            still = 0
            diffs = []
            try:
                for _ in self.loop(timeout=self.LAND_TIMEOUT):
                    if not self.is_flying():
                        break
                    self.joystick.fly_down_hold(True)
                    keepalive = getattr(self.joystick, 'action_keepalive', None)
                    if keepalive is not None:
                        keepalive()
                    small = cv2.resize(self.device.image[150:560, 250:1000], (75, 41), interpolation=cv2.INTER_AREA)
                    change = float(cv2.absdiff(small, last).mean()) if last is not None else 99.
                    diffs.append(round(change, 1))
                    still = still + 1 if change < LAND_STILL else 0
                    last = small
                    if still >= LAND_STILL_FRAMES:
                        break
            finally:
                self.joystick.fly_vertical_release()
                self.joystick.release()
                logger.info(f'[Land] scene change per frame: {diffs[-40:]}')
        if self.is_mounted():
            self.mount_set(False)
        if self.is_flying() or self.is_mounted():
            logger.warning('Still on the mount')
            return False
        return True

    def team_goto(self) -> bool:
        """
        page_team, giving up after TEAM_OPEN_TRIES taps on 编队 that do not open it. Live 12-16 02:03 and 02:05:
        after a game restart inside the T28 rescue PL20398 (挑战目标 and its fight still on), MENU_GOTO_TEAM was
        tapped 11 times until GameTooManyClickError and two challenges failed before they were reached.

        Returns:
            bool: If on page_team, False with the world HUD back on when 编队 is refused

        Pages:
            in: any
            out: page_team, or page_main if refused
        """
        self.ui_goto(page_menu)
        tries = 0
        for _ in self.loop(skip_first=False, timeout=30):
            if self.ui_page_appear(page_team):
                return True
            if self.ui_page_appear(page_menu):
                if tries >= self.TEAM_OPEN_TRIES:
                    break
                if self.appear_then_click(MENU_GOTO_TEAM, interval=3):
                    tries += 1
                continue
            if self.ui_additional():
                continue
        logger.warning(f'编队 did not open after {tries} taps (a fight or a running challenge)')
        self.team_keep_frame('combat_refused')
        self.device.click_record_clear()
        self.ui_goto_main()
        return False

    def team_settle(self, seconds: float = 1.0):
        """Wait on fresh screenshots, a tap needs a moment to show."""
        wait = Timer(seconds, count=2).start()
        for _ in self.loop(skip_first=False, timeout=seconds + 5):
            if wait.reached():
                break

    def team_keep_frame(self, tag: str):
        """Keep the editor's frame for the developer, log/team, see module/base/frames.py"""
        if debug_frames():
            save_frame(self.device.image, 'team', tag)

    # Reading
    def team_toggle_names(self, on: bool):
        """
        Pages:
            in: 快捷编队
        """
        want, other = (NAME_TOGGLE_ON, NAME_TOGGLE_OFF) if on else (NAME_TOGGLE_OFF, NAME_TOGGLE_ON)
        for _ in self.loop(skip_first=False, timeout=10):
            if self.appear(want):
                return True
            if self.appear_then_click(other, interval=2):
                continue
        logger.warning('The name switch of 快捷编队 did not change')
        return False

    def team_cell_has_card(self, row: int, col: int) -> bool:
        """A card is a bright rounded tile, an empty cell shows the blurred scene"""
        x, y = CARD_X0 + col * CARD_DX, CARD_Y[row]
        crop = self.device.image[y - 40:y + 40, x - 30:x + 30]
        return crop.size > 0 and float(crop.std()) > 28

    def team_cards_read(self, names: bool = True) -> List[Card]:
        """
        Returns:
            list[Card]: Every card of the editor with its name (names on) or level (names off) read;
                the avatar's card has the name AVATAR

        Pages:
            in: 快捷编队, 显示名字 on for names, off for levels
        """
        cells, texts = [], []
        for r in range(CARD_ROWS):
            for c in range(CARD_COLS):
                if not self.team_cell_has_card(r, c):
                    continue
                text = OCR_TEAM_CELLS[r][c].ocr_single_line(self.device.image)
                if not text.strip():
                    continue
                cells.append((r, c))
                texts.append(text)
        if names:
            known = resolve_card_names(texts)
            unknown = [text for text, name in zip(texts, known) if name in ('', AVATAR)]
            if len(unknown) == 1:
                learn_name(unknown[0])
            logger.attr('TeamCards', [name or '?' for name in known])
            return [Card(r, c, name) for (r, c), name in zip(cells, known) if name]
        cards = []
        for (r, c), text in zip(cells, texts):
            digits = ''.join(ch for ch in text if ch.isdigit())
            cards.append(Card(r, c, '', level=int(digits) if digits else 0))
        return cards

    def team_badge_read(self, card: Card) -> int:
        """
        Returns:
            int: the slot number on the corner of the card, 0 for none. The corner is pasted at the first card's
                place, where the three digit templates sit
        """
        x0, y0 = CARD_X0 - 40, CARD_Y[0] - 46
        corner = self.device.image[card.y - 46:card.y - 26, card.x - 40:card.x - 20]
        if corner.shape[:2] != (20, 20):
            return 0
        canvas = np.zeros_like(self.device.image)
        canvas[y0:y0 + 20, x0:x0 + 20] = corner
        found = [digit for digit, badge in enumerate((BADGE_1, BADGE_2, BADGE_3), 1) if get_button(badge).match(canvas)]
        return found[0] if len(found) == 1 else 0

    def team_read_all(self) -> List[Card]:
        """
        Names, levels and slots of every card.

        Pages:
            in: 快捷编队
        """
        self.team_toggle_names(True)
        self.team_settle(1.0)
        cards = self.team_cards_read(names=True)
        for card in cards:
            card.slot = self.team_badge_read(card)
        self.team_toggle_names(False)
        self.team_settle(1.0)
        self.team_keep_frame('levels')
        levels = {(c.row, c.col): c.level for c in self.team_cards_read(names=False)}
        for card in cards:
            card.level = levels.get((card.row, card.col), 0)
        self.team_toggle_names(True)
        return cards

    # Moving around
    def team_quick_open(self) -> bool:
        """
        Pages:
            in: page_team
            out: 快捷编队
        """
        for _ in self.loop(timeout=20):
            if self.appear(QUICK_TEAM_CHECK):
                return True
            # The active squad has the button alone at the right, any other squad has it next to 启用编队
            if self.appear_then_click(QUICK_TEAM_BUTTON, interval=3):
                continue
            if self.appear_then_click(QUICK_TEAM_BUTTON_2, interval=3):
                continue
        logger.warning('快捷编队 did not open')
        return False

    def team_quick_close(self) -> bool:
        """Leave without saving.

        Pages:
            in: 快捷编队
            out: page_team
        """
        for _ in self.loop(timeout=15):
            if not self.appear(QUICK_TEAM_CHECK):
                return True
            if self.appear_then_click(QUICK_TEAM_CLOSE, interval=2):
                continue
        return False

    def team_confirm(self) -> bool:
        """
        Pages:
            in: 快捷编队
            out: page_team
        """
        for _ in self.loop(timeout=20):
            if not self.appear(QUICK_TEAM_CHECK):
                return True
            if self.appear_then_click(QUICK_TEAM_CONFIRM, interval=3):
                continue
        logger.warning('确认编队 did not close the editor')
        return False

    def team_squad_list_open(self) -> bool:
        """
        Pages:
            in: page_team
            out: 预设编队 (the squad list) open
        """
        for _ in self.loop(timeout=15):
            if self.appear(SQUAD_LIST_CHECK):
                return True
            if self.appear_then_click(SQUAD_LIST_BUTTON, interval=3):
                continue
        return False

    def team_squad_shown(self) -> int:
        """
        Returns:
            int: The squad on show (1..4): its row of the list has the yellow tick, 0 if none is seen

        Pages:
            in: 预设编队 open
        """
        if not self.appear(SQUAD_SHOWN_MARK):
            return 0
        area = get_button(SQUAD_SHOWN_MARK).area
        y = (area[1] + area[3]) / 2 + SHOWN_MARK_DY
        return min(range(len(PRESET_Y)), key=lambda i: abs(PRESET_Y[i] - y)) + 1

    def team_squad_is_active(self) -> bool:
        """
        The squad on show is the active one: 快速编队 alone at the right, another squad has 启用编队 there.

        Pages:
            in: page_team
        """
        for _ in self.loop(skip_first=False, timeout=5):
            if self.appear(QUICK_TEAM_BUTTON):
                return True
            if self.appear(SQUAD_ACTIVATE):
                return False
        return False

    def team_squad_active(self) -> int:
        """
        Which squad is the active one. The tick of the list marks the squad on show, which page_team opens on the
        active one: that squad is checked first, then the others one by one.

        Returns:
            int: 1..4, 0 if none reads as active

        Pages:
            in: page_team
            out: page_team, the active squad on show
        """
        if not self.team_squad_list_open():
            return 0
        shown = self.team_squad_shown()
        self.team_keep_frame('combat_list')
        logger.attr('SquadShown', shown)
        order = [shown] if shown else []
        order += [i for i in range(1, len(PRESET_Y) + 1) if i != shown]
        for index in order:
            if self.team_squad_select(index) and self.team_squad_is_active():
                logger.attr('SquadActive', index)
                return index
        logger.warning('No squad reads as the active one')
        return 0

    def team_squad_select(self, index: int) -> bool:
        """
        Show squad `index` (1..4) of the preset list: the list closes by itself after a squad is tapped.

        Pages:
            in: page_team
            out: page_team
        """
        if not self.team_squad_list_open():
            return False
        y = PRESET_TAP_Y[min(max(index, 1), len(PRESET_TAP_Y)) - 1]
        preset = ClickButton((PRESET_X - 200, y - 8, PRESET_X + 200, y + 8), name=f'PRESET_{index}')
        self.device.click(preset)
        self.team_settle(1.0)
        # Another squad closes the list by itself, the squad that is shown already leaves it open, and the list
        # button does not close it: a tap on the scene does
        for _ in self.loop(timeout=10):
            if not self.appear(SQUAD_LIST_CHECK):
                return True
            self.click_interval(LIST_BLANK, interval=2)
        return False

    def team_squad_activate(self) -> bool:
        """
        Make the shown squad the active one, the one the world and the dungeons take.

        Returns:
            bool: If it is the active squad now

        Pages:
            in: page_team
        """
        for _ in self.loop(timeout=10):
            if self.appear(QUICK_TEAM_BUTTON):
                return True
            if self.appear_then_click(SQUAD_ACTIVATE, interval=3):
                continue
        return False

    # Changing
    def team_fill(self, names: Sequence[str], max_rounds: int = 8) -> bool:
        """
        Put `names` in slots 1..3: tap a slot, tap the card of the wanted character, until the badges agree.

        Pages:
            in: 快捷编队
        """
        for round_ in range(max_rounds):
            self.device.screenshot()
            cards = self.team_cards_read(names=True)
            by_name = {c.name: c for c in cards}
            if AVATAR in by_name:
                by_name['星临者'] = by_name[AVATAR]
            for card in cards:
                card.slot = self.team_badge_read(card)
            in_slot = {c.slot: c for c in cards if c.slot}
            wrong = [i for i, want in enumerate(names, 1)
                     if in_slot.get(i) is None or in_slot[i] is not by_name.get(want)]
            if not wrong:
                return True
            i = wrong[0]
            want = names[i - 1]
            if want not in by_name:
                logger.warning(f'{want} is not on the cards, skipped')
                return False
            logger.info(f'Slot {i}: {want} (round {round_ + 1})')
            self.device.click(ClickButton((SLOT_X[i - 1] - 50, SLOT_Y - 55, SLOT_X[i - 1] + 50, SLOT_Y + 55),
                                          name=f'TEAM_SLOT_{i}'))
            self.team_settle(0.8)
            self.device.click(by_name[want].button)
            self.team_settle(0.8)
        return False

    # Kibo
    def team_kibo_page(self) -> int:
        """Number of the kibo house on show (奇波小屋N号), 0 if it cannot be read"""
        for _ in range(3):
            digits = ''.join(ch for ch in OCR_KIBO_HOUSE.ocr_single_line(self.device.image) if ch.isdigit())
            if digits:
                return int(digits)
            self.team_settle(0.6)
        return 0

    def team_kibo_open(self, slot: int) -> bool:
        """
        Show the kibo list of a slot: the tap goes first, the list of another slot may be on show already.

        Pages:
            in: 快捷编队
        """
        icon = ClickButton((KIBO_ICON_X[slot - 1] - 25, KIBO_ICON_Y - 25, KIBO_ICON_X[slot - 1] + 25,
                            KIBO_ICON_Y + 25), name=f'TEAM_KIBO_ICON_{slot}')
        for _ in range(4):
            self.device.click(icon)
            self.team_settle(1.5)
            if self.appear(KIBO_PICK_CHECK):
                return True
        self.team_keep_frame(f'kibo_open_{slot}')
        return False

    def team_kibo_arrow(self, arrow: ClickButton) -> bool:
        """If the arrow to another house is there: the first house has none to the left, the last none to the right"""
        x1, y1, x2, y2 = arrow.area
        return int((self.device.image[y1:y2, x1:x2].min(axis=2) >= KIBO_ARROW_WHITE).sum()) >= KIBO_ARROW_PX

    def team_kibo_flip(self, arrow: ClickButton, current: int) -> int:
        """
        One page of the kibo houses, until the house number on show changed. 12-19 a single tap with a fixed wait
        read the same house again and ended the scan after one house ("2 at hand in 1 houses"); 12-21 squad 3's
        scan stopped the same way at house 11 of 20.

        Returns:
            int: The house on show now, `current` if it did not change (the first or the last house)
        """
        for _ in range(KIBO_FLIP_TRIES):
            self.device.click(arrow)
            # All houses are walked through each way, which is no stuck tap
            self.device.click_record_clear()
            wait = Timer(KIBO_FLIP_WAIT, count=3).start()
            for _ in self.loop(skip_first=False, timeout=KIBO_FLIP_WAIT + 3):
                page = self.team_kibo_page()
                if page and page != current:
                    # the new house slides in: one more frame for its cells
                    self.team_settle(0.4)
                    return page
                if wait.reached():
                    break
        return current

    def team_kibo_goto(self, page: int) -> bool:
        current = self.team_kibo_page()
        for _ in range(KIBO_PAGE_MAX + 2):
            if current == page:
                return True
            if current == 0:
                return False
            after = self.team_kibo_flip(KIBO_NEXT if current < page else KIBO_PREV, current)
            if after == current:
                return False
            current = after
        return False

    def team_kibo_read_house(self, house: int, identify_home: bool,
                             own: Sequence[Tuple[str, int]] = ()) -> List[Owned]:
        """
        Every kibo of the house on show: its species by sprite (the label narrows it), its level with 显示名字
        off, 家园中 for one at work in the homestead (identified only if `identify_home`, it costs a full search).

        Pages:
            in: the kibo list, 显示名字 on
            out: the kibo list, 显示名字 on
        """
        image = self.device.image
        cells = [(r, c) for r in range(3) for c in range(10) if team_picker.cell_occupied(image, r, c)]
        texts = {(r, c): OCR_KIBO_CELLS[r][c].ocr_single_line(image) for r, c in cells}
        windows = {(r, c): team_picker.cell_window(image, r, c).copy() for r, c in cells}
        levels = {}
        if cells and self.team_toggle_names(False):
            self.team_settle(0.6)
            for r, c in cells:
                if not team_picker.label_busy(texts[(r, c)]):
                    levels[(r, c)] = int(team_picker.OCR_KIBO_LEVELS[r][c].ocr_single_line(self.device.image) or 0)
            self.team_toggle_names(True)
        names = team_picker.fighters()
        out = []
        for r, c in cells:
            busy = team_picker.label_busy(texts[(r, c)])
            if busy == 'home' and not identify_home:
                out.append(Owned(house, r, c, '', 0, home=True))
                continue
            species, _ = team_picker.identify(windows[(r, c)], texts[(r, c)], names)
            if not species and own:
                # The squad's own kibo are lit and dimmed in its list: told by the slots it fills, at their level
                species = team_picker.identify_own(windows[(r, c)], levels.get((r, c), 0), own, names,
                                                   texts[(r, c)])
            out.append(Owned(house, r, c, names.get(species, ''), levels.get((r, c), 0), home=busy == 'home'))
        return out

    def team_kibo_scan(self, identify_home: bool = False, own: Sequence[Tuple[str, int]] = ()) -> List[Owned]:
        """
        Args:
            identify_home: tell the species of the kibo at work in the homestead too
            own: (name, level) of the kibo the squad of the list carries (team_slots_kibo), lit and dimmed in it

        Returns:
            list[Owned]: every kibo of the houses, the kibo of every squad included (the list shows them all, the
                squad's own ones lit), species '' where it could not be told

        Pages:
            in: the kibo list
        """
        found: List[Owned] = []
        if not self.team_toggle_names(True) or not self.team_kibo_goto(1):
            logger.warning('The kibo list did not show house 1')
        page = self.team_kibo_page()
        houses = 0
        for _ in range(KIBO_PAGE_MAX):
            if page == 0:
                break
            houses += 1
            found += self.team_kibo_read_house(page, identify_home, own)
            if not self.team_kibo_arrow(KIBO_NEXT):
                break
            after = self.team_kibo_flip(KIBO_NEXT, page)
            if after == page:
                # The arrow is there and the house does not turn: kept for a look
                self.team_keep_frame(f'kibo_flip_{page}')
                break
            page = after
        known = [k for k in found if k.name]
        logger.info(f'[Kibo] {len(known)} told apart of {len(found)} in {houses} houses '
                    f'({sum(1 for k in found if k.home)} at work in the homestead)')
        if houses <= 1 or len(found) < 5:
            self.team_keep_frame('kibo_scan_short')
        return found

    def team_slots_kibo(self) -> List[Tuple[str, int]]:
        """
        Returns:
            list[tuple[str, int]]: (kibo name, level) of slots 1..3 of the editor, ('', 0) for an empty slot

        Pages:
            in: 快捷编队, no kibo card open (it covers slot 3)
        """
        names = team_picker.fighters()
        out = []
        for slot in (1, 2, 3):
            species, level = team_picker.slot_kibo(self.device.image, slot)
            out.append((names.get(species, ''), level))
        return out

    def team_kibo_put(self, slot: int, kibo: Owned) -> bool:
        """
        Put one kibo on a slot: open the slot's list, turn to its house, tap it (applied at once, saved only by
        确认编队), close the stats card it opens and check the slot shows it. A tap on the kibo a slot carries takes
        it off again (KiboSkill 12-19), so the cell is tapped a second time only if the slot did not change at all.

        Pages:
            in: 快捷编队
            out: 快捷编队, the kibo list of the slot open
        """
        for _ in range(2):
            if not self.team_kibo_open(slot) or not self.team_kibo_goto(kibo.house):
                continue
            before = team_picker.slot_window(self.device.image, slot).copy()
            x, y = team_picker.cell_xy(kibo.row, kibo.col)
            self.device.click(ClickButton((x - 35, y - 55, x + 35, y - 5), name=f'TEAM_KIBO_{kibo.name}'))
            self.team_settle(1.2)
            # The stats card of the kibo covers the icons of the other slots until a tap on the scenery closes it
            self.device.click(KIBO_CARD_CLOSE)
            self.team_settle(0.8)
            self.device.screenshot()
            if team_picker.slot_shows(self.device.image, slot, kibo.name):
                return True
            after = team_picker.slot_window(self.device.image, slot)
            changed = float(cv2.absdiff(before, after).mean())
            logger.warning(f'Slot {slot} does not show {kibo.name} Lv{kibo.level} (change {changed:.1f})')
            if changed > 4:
                break
        self.team_keep_frame(f'kibo_put_{slot}')
        return False

    def team_kibo_choose(self, names: Sequence[str], pool: Sequence[Owned], levels: Dict[str, int],
                         mode: str, current: Optional[Dict[str, Optional[Owned]]] = None) -> Dict[str, Optional[Owned]]:
        """
        The kibo for each member by the setting TeamSet.KiboMode: `guide` the kibo that suits each character
        (tasks/tool/team_guide.py), `mark` the marks the squad needs (tasks/tool/team_kibo.py), the higher level
        of a species first.
        """
        if mode == 'mark':
            wanted = kibo_assign(names, [k.name for k in pool])
            chosen, used = {}, set()
            for member in names:
                same = sorted((k for k in pool if k.name == wanted.get(member) and k.key not in used),
                              key=lambda k: -k.level)
                chosen[member] = same[0] if same else None
                if same:
                    used.add(same[0].key)
            return chosen
        return guide_assign(names, pool, levels, current=current)

    def team_kibo_assign(self, names: Sequence[str], taken: Sequence[str] = (),
                         levels: Optional[Dict[str, int]] = None, prefer: Sequence[str] = ()) -> Dict[str, str]:
        """
        Pick and put a kibo on each member of the squad open in the editor (TeamSet.KiboMode).

        Args:
            names: members, slot 1 first
            taken: kibo species the other squads hold, one entry per kibo, left out of the choice
            levels: character levels
            prefer: kibo species given out first when at hand, in this order (a taunt for T23), the rest by the mode

        Returns:
            dict[str, str]: member -> kibo species set

        Pages:
            in: 快捷编队
        """
        mode = self.config.cross_get('TeamSet', 'TeamSet', 'KiboMode', 'guide')
        home = self.config.cross_get('TeamSet', 'TeamSet', 'KiboHome', 'skip') == 'use'
        if mode == 'keep':
            return {}
        self.device.screenshot()
        own = self.team_slots_kibo()
        if not self.team_kibo_open(1):
            logger.warning('The kibo list did not open')
            return {}
        found = self.team_kibo_scan(identify_home=home, own=own)
        pool = [k for k in found if k.name and (home or not k.home)]
        for name in taken:
            spot = next((k for k in sorted(pool, key=lambda k: -k.level) if k.name == name), None)
            if spot is not None:
                pool.remove(spot)
        current = squad_current({'names': list(names), 'kibo': [list(k) for k in own]}, pool)
        first = prefer_kibo(names, pool, prefer)
        if prefer:
            logger.attr('PreferKibo', {m: f'{k.name} Lv{k.level}' for m, k in first.items()} or 'none at hand')
        used = {k.key for k in first.values()}
        rest = [n for n in names if n not in first]
        wanted = self.team_kibo_choose(rest, [k for k in pool if k.key not in used], levels or {}, mode, current)
        wanted.update(first)
        logger.attr('Kibo', {m: (f'{k.name} Lv{k.level}' if k else None) for m, k in wanted.items()})
        done = {}
        for slot, member in enumerate(names, 1):
            kibo = wanted.get(member)
            if kibo is not None and [kibo.name, kibo.level] == list(own[slot - 1]):
                done[member] = kibo.name
            elif kibo is not None and self.team_kibo_put(slot, kibo):
                logger.info(f'{member}: {kibo.name} Lv{kibo.level} ({explain(member, kibo.name, names)})')
                done[member] = kibo.name
            elif own[slot - 1][0]:
                done[member] = own[slot - 1][0]
        return done

    def team_state_save(self, data: dict):
        f = team_file(self.config.config_name)
        old = f.load()
        old.update(data)
        old['time'] = int(time.time())
        f.save(old)

    def team_activate_policy(self, policy: str, planned, roster) -> None:
        """
        Which squad is the active one: the world, the dungeons and the growing tasks all take it.
        `lagging` is the squad furthest behind in level, so the planner raises each squad in turn.
        """
        if policy == 'keep' or not planned:
            return
        index = 1
        if policy == 'lagging':
            levels = [average_level(s, roster) for s in planned]
            index = levels.index(min(levels)) + 1
        logger.info(f'Active squad: {index}')
        self.ui_goto(page_team)
        if self.team_squad_select(index) and self.team_squad_activate():
            squad_record.squad_save(self.config.config_name, [roster.get(n, 0) for n in planned[index - 1]])
            # The choice made here is the one to keep, a combat preset switched in earlier has nothing to go back to
            combat = team_file(self.config.config_name).load().get('combat') or {}
            if combat.get('restore'):
                self.team_state_save({'combat': {**combat, 'restore': 0}})

    # Combat preset
    def team_combat_fill(self, slot: int, state: dict, exclude: Sequence[str] = (),
                         prefer: Sequence[str] = ()) -> bool:
        """
        Put the strongest trio of the roster in squad `slot`, planned again on every call from the levels on the
        cards, with kibo by the same mark scoring as the growth squads. A squad that already holds the trio is
        left as it is (and its kibo too, once set).

        Args:
            exclude: Characters kept out besides TeamSet.Exclude (the other team of a stage of two teams)
            prefer: Kibo species wanted on the squad (team_kibo_assign). A squad set with other ones, or set for
                a wish that is over, gets its kibo picked again

        Returns:
            bool: If the squad holds the trio

        Pages:
            in: page_team
            out: page_team, squad `slot` on show
        """
        combat = state.setdefault('combat', {})
        if not self.team_squad_select(slot) or not self.team_quick_open():
            logger.warning(f'Squad {slot} could not be opened')
            return False
        cards = self.team_read_all()
        roster = {('星临者' if c.name == AVATAR else c.name): c.level for c in cards if c.name}
        current = {c.slot: ('星临者' if c.name == AVATAR else c.name) for c in cards if c.slot}
        current = tuple(current[i] for i in sorted(current))
        exclude = parse_names(self.config.cross_get('TeamSet', 'TeamSet', 'Exclude', '')) + list(exclude)
        names = combat_squad(roster, exclude=exclude)
        logger.info(f'[Roster] {roster}')
        logger.attr('CombatSquad', f'{" · ".join(names)} (squad {slot} holds {" · ".join(current) or "nobody"})')
        if len(names) < SQUAD_SIZE:
            self.team_quick_close()
            return False
        same = set(current) == set(names)
        if same:
            names = current
        elif not self.team_fill(names):
            logger.warning(f'Squad {slot}: {names} not completed, left unsaved')
            self.team_quick_close()
            return False
        kibo = combat.get('kibo') if same and sorted(combat.get('names') or []) == sorted(names) else None
        if kibo and list(prefer) != list(combat.get('prefer') or ()):
            kibo = None
        changed = not same
        if not kibo and self.config.cross_get('TeamSet', 'TeamSet', 'KiboMode', 'guide') != 'keep':
            kibo = self.team_kibo_assign(names, taken=kibo_taken(state, slot), levels=roster, prefer=prefer)
            changed = True
        if changed:
            if not self.team_confirm():
                self.team_quick_close()
                return False
            logger.info(f'Squad {slot}: {" · ".join(names)} saved')
        else:
            self.team_quick_close()
        combat.update(names=list(names), kibo=kibo or {}, prefer=list(prefer))
        state['roster'] = roster
        return True

    def team_combat(self, enable: bool, prefer: Sequence[str] = ()) -> bool:
        """
        Fight the open-world challenges with the strongest characters: switch to the combat preset, the first
        squad after the growth squads, and later back to the squad that was active before. The squad to go back
        to is kept in the team file, a run cut short goes back on the next call.

        Args:
            enable: True to switch to the combat preset, False to go back
            prefer: Kibo species wanted on the preset (team_combat_fill)

        Returns:
            bool: If the wanted squad is the active one

        Pages:
            in: any
            out: page_main
        """
        file = team_file(self.config.config_name)
        state = file.load()
        combat = state.setdefault('combat', {})
        restore = int(combat.get('restore') or 0)
        if not enable and not restore:
            return True
        logger.hr('Combat squad' if enable else 'Combat squad, back', level=2)
        # 编队 does not open in the air
        if not self.team_land():
            logger.warning('Still on the flying mount, the squad stays as it is')
            return False
        if not self.team_goto():
            return False
        ok = False
        if enable:
            slot = combat_slot(self.config.cross_get('TeamSet', 'TeamSet', 'Squads', 2))
            active = self.team_squad_active()
            if active and self.team_combat_fill(slot, state, prefer=prefer):
                # Already on the combat preset: keep the squad remembered from before, if any
                if active != slot:
                    # What the fights were weighed against until now (tasks/combat/squad_record.py), to put back
                    combat['restore_levels'] = (planned_levels(state, active)
                                                or squad_record.squad_levels(self.config.config_name) or [])
                restore = restore if active == slot else active
                ok = active == slot or self.team_squad_activate()
                if ok:
                    combat.update(slot=slot, restore=restore)
                    roster = state.get('roster') or {}
                    squad_record.squad_save(self.config.config_name, [roster.get(n, 0) for n in combat['names']])
                    logger.info(f'Combat squad {slot} active, squad {restore or "-"} to go back to')
            self.team_keep_frame('combat_on')
        else:
            ok = self.team_squad_select(restore) and self.team_squad_activate()
            if ok:
                combat['restore'] = 0
                squad_record.squad_save(self.config.config_name,
                                        planned_levels(state, restore) or combat.get('restore_levels') or [])
                logger.info(f'Squad {restore} active again')
            self.team_keep_frame('combat_off')
        state['time'] = int(time.time())
        file.save(state)
        self.ui_goto_main()
        return ok

    def team_two(self, end_main: bool = True) -> Optional[Tuple[int, int, List[str], List[str]]]:
        """
        Two teams with no member in common, for the stages of 日渡尘影 that take two (恒溯圜影 / 汐变圜影): the
        active squad as it is (the player's main team, only read), and the combat preset planned again as the
        strongest trio without its members. The growth squads are never written.

        Args:
            end_main: False to stay on 编队 (the caller goes on through the menu: back on the field an enemy that
                comes near starts a fight and menus refuse to open in it)

        Returns:
            (first preset, second preset, first names, second names), None if the squads could not be read

        Pages:
            in: any
            out: page_main, page_team if not end_main
        """
        logger.hr('Two teams', level=2)
        if not self.team_land() or not self.team_goto():
            return None
        state = team_file(self.config.config_name).load()
        slot = combat_slot(self.config.cross_get('TeamSet', 'TeamSet', 'Squads', 2))
        active = self.team_squad_active()
        # The combat preset switched in for a world fight: the squad it goes back to is the main team
        first = int((state.get('combat') or {}).get('restore') or 0) if active == slot else active
        result = None
        if first and first != slot and self.team_squad_select(first) and self.team_quick_open():
            cards = self.team_read_all()
            members = {c.slot: ('星临者' if c.name == AVATAR else c.name) for c in cards if c.slot}
            names = [members[i] for i in sorted(members)]
            self.team_quick_close()
            logger.attr('FirstTeam', f'squad {first}: {" · ".join(names)}')
            if names and self.team_combat_fill(slot, state, exclude=names):
                second = list((state.get('combat') or {}).get('names') or [])
                if not set(second) & set(names):
                    result = (first, slot, names, second)
                    state.setdefault('combat', {}).setdefault('abyss', {}).update(first=first, names=[names, second])
        if result is None:
            logger.warning(f'No two teams without a common member (active squad {active}, combat preset {slot})')
        state['time'] = int(time.time())
        team_file(self.config.config_name).save(state)
        # 编队 left with a squad on show that is not the active one asks 当前队伍预设尚未启用，您要直接退出吗？
        # (live 12-18): the active squad is shown again first
        if active:
            self.team_squad_select(active)
        if end_main:
            self.ui_goto_main()
        return result

    def team_squad_open_read(self, index: int) -> Optional[dict]:
        """
        Show squad `index`, open its editor and read it.

        Returns:
            dict: {'names': [member per slot], 'levels': {member: level}, 'kibo': [[name, level] per slot]},
                None if it did not open

        Pages:
            in: page_team
            out: 快捷编队 of the squad
        """
        if not self.team_squad_select(index) or not self.team_quick_open():
            logger.warning(f'Squad {index} could not be opened')
            return None
        cards = self.team_read_all()
        self.team_settle(0.6)
        members = {c.slot: ('星临者' if c.name == AVATAR else c.name) for c in cards if c.slot}
        names = [members.get(i, '') for i in (1, 2, 3)]
        levels = {('星临者' if c.name == AVATAR else c.name): c.level for c in cards if c.name}
        self.device.screenshot()
        kibo = [list(k) for k in self.team_slots_kibo()]
        logger.attr(f'Squad{index}', ' · '.join(f'{n or "-"}({k[0] or "-"} Lv{k[1]})' for n, k in zip(names, kibo)))
        return {'names': names, 'levels': {n: levels.get(n, 0) for n in names if n}, 'kibo': kibo}

    def team_squad_put_kibo(self, index: int, names: Sequence[str], want: Dict[str, Optional[Owned]],
                            current: Sequence[Sequence]) -> Dict[str, str]:
        """
        Put the wanted kibo on squad `index` (its editor open) and save it; slots that already carry their kibo are
        not touched, nothing changed leaves without saving.

        Returns:
            tuple[dict[str, str], bool]: member -> kibo now carried, if the squad was saved
        """
        changed, done = False, {}
        for slot, member in enumerate(names, 1):
            kibo = want.get(member) if member else None
            if kibo is None:
                if member and current[slot - 1][0]:
                    done[member] = current[slot - 1][0]
                continue
            if list(current[slot - 1]) == [kibo.name, kibo.level]:
                done[member] = kibo.name
                continue
            if self.team_kibo_put(slot, kibo):
                changed = True
                done[member] = kibo.name
                logger.info(f'Squad {index} {member}: {current[slot - 1][0] or "-"} Lv{current[slot - 1][1]} -> '
                            f'{kibo.name} Lv{kibo.level} ({explain(member, kibo.name, [n for n in names if n])})')
            elif current[slot - 1][0]:
                done[member] = current[slot - 1][0]
        if changed:
            if not self.team_confirm():
                self.team_quick_close()
                return {}, False
            logger.info(f'Squad {index}: kibo saved')
        else:
            self.team_quick_close()
        return done, changed

    def team_targets_rows(
            self, targets: Dict[int, Dict[str, Owned]], plan: Dict[int, Dict[str, Optional[Owned]]]
    ) -> List[dict]:
        """
        Rows of the leveling queue in team.json `kibo_targets`: the guide's kibo a member waits for until it reaches
        the level of the kibo it carries (KiboPlanner plans their growth, a later run swaps them in).

        Returns:
            list[dict]: rows to persist after a real kibo pass (or only to log in a preview)
        """
        rows, seen = [], set()
        # in the order the squads chose (the main squad first), QUEUE_MAX kibo at most
        for index, queue in targets.items():
            for member, kibo in queue.items():
                if kibo.key in seen or len(rows) >= QUEUE_MAX:
                    continue
                seen.add(kibo.key)
                # the kibo it carries after this run: the level the queued one has to reach
                chosen = (plan.get(index) or {}).get(member)
                now = [chosen.name, chosen.level] if chosen is not None else ['', 0]
                rows.append({'squad': index, 'member': member, 'kibo': kibo.name, 'level': kibo.level,
                             'house': kibo.house, 'row': kibo.row, 'col': kibo.col, 'current': now[0],
                             'current_level': now[1]})
                logger.info(f'Leveling queue: squad {index} {member} {kibo.name} Lv{kibo.level} '
                            f'(carries {now[0] or "-"} Lv{now[1]})')
        return rows

    def team_kibo_pass(self, restore: bool = False, dry: Optional[bool] = None) -> int:
        """
        The kibo of every squad, the characters left as they are (TeamSet.Action kibo / restore). Every squad is
        read first; a real run backs its kibo up before changing it, then each squad in squad_order() takes its kibo
        by TeamSet.KiboMode from what the squads before it left (restore: the kibo of the newest backup). A preview
        only logs the plan and queue, without writing team.json or the backup.

        Returns:
            int: squads saved

        Pages:
            in: any
            out: page_main, the active squad as it was
        """
        cfg = self.config.TeamSet
        logger.hr('Kibo restore' if restore else 'Kibo of every squad', level=1)
        backup = backup_last(self.config.config_name) if restore else {}
        if restore and not backup:
            logger.warning('No kibo backup to put back')
            return 0
        if not self.team_land() or not self.team_goto():
            return 0
        state = team_file(self.config.config_name).load()
        active = self.team_squad_active()
        squads, pool = {}, []
        for index in range(1, len(PRESET_Y) + 1):
            read = self.team_squad_open_read(index)
            if read is None:
                continue
            squads[index] = read
            if not pool:
                home = cfg.KiboHome == 'use'
                if self.team_kibo_open(1):
                    pool = self.team_kibo_scan(identify_home=home, own=[tuple(k) for k in read['kibo']])
            self.team_quick_close()
        if not squads or not pool:
            logger.warning('The squads or the kibo houses could not be read, nothing changed')
            if active:
                self.team_squad_select(active)
            self.ui_goto_main()
            return 0
        known = [k for k in pool if k.name]
        dry_run = cfg.DryRun if dry is None else dry
        target_rows = None
        if restore:
            plan, used = {}, set()
            for index, line in (backup.get('squads') or {}).items():
                index = int(index)
                if index not in squads:
                    continue
                want = {}
                for member, (name, level) in zip(line.get('names') or [], line.get('kibo') or []):
                    kibo = find_kept(known, name, level, used) if name else None
                    if kibo is not None:
                        used.add(kibo.key)
                    want[member] = kibo
                plan[index] = want
            order = sorted(plan)
        else:
            home = cfg.KiboHome == 'use'
            pool = [k for k in known if home or not k.home]
            order = squad_order(list(squads), active, state.get('combat') or {})
            targets = {}
            plan = plan_all(squads, pool, order,
                            lambda names, left, levels, current: self.team_kibo_choose(
                                names, left, levels, cfg.KiboMode, current),
                            held=squads_held(squads, known), share=KIBO_SHARE,
                            targets=targets if cfg.KiboMode == 'guide' else None,
                            open_squads=[int((state.get('combat') or {}).get('slot') or 0)])
            target_rows = self.team_targets_rows(targets, plan)
        for index in order:
            want = plan.get(index) or {}
            logger.attr(f'Plan{index}', {m: (f'{k.name} Lv{k.level}' if k else None) for m, k in want.items()})
        if dry_run:
            logger.info('Preview only, nothing is saved')
            if active:
                self.team_squad_select(active)
            self.ui_goto_main()
            return 0
        if not restore:
            backup_write(self.config.config_name,
                         {i: {'names': s['names'], 'kibo': s['kibo']} for i, s in squads.items()})
            self.team_state_save({'kibo_targets': target_rows})
        saved = 0
        kibo_state = state.get('kibo') or {}
        for index in order:
            names = squads[index]['names']
            if not self.team_squad_select(index) or not self.team_quick_open():
                continue
            # read again: a squad before it may have taken one of its kibo
            self.device.screenshot()
            current = [list(k) for k in self.team_slots_kibo()]
            done, changed = self.team_squad_put_kibo(index, names, plan.get(index) or {}, current)
            if done:
                saved += changed
                kibo_state[str(index)] = done
        update = {'kibo': kibo_state, 'kibo_targets': []} if restore else {'kibo': kibo_state}
        combat = state.get('combat') or {}
        slot = str(combat.get('slot') or '')
        if slot in kibo_state and sorted(combat.get('names') or []) == sorted(kibo_state[slot]):
            # the combat preset keeps the kibo set here (team_combat_fill sets kibo only when it has none)
            update['combat'] = {**combat, 'kibo': kibo_state[slot]}
        self.team_state_save(update)
        if active:
            self.team_squad_select(active)
        self.ui_goto_main()
        logger.info(f'Kibo set on {saved}/{len(order)} squads')
        return saved

    @alasio_task('TeamSet')
    def run(self):
        cfg = self.config.TeamSet
        if cfg.Action in ('kibo', 'restore'):
            self.team_kibo_pass(restore=cfg.Action == 'restore')
            return
        logger.hr('Team setup', level=1)
        if not self.team_land():
            logger.error('The character cannot get off the flying mount, 编队 would not open')
            return
        self.ui_goto(page_team)
        if not self.team_quick_open():
            return
        cards = self.team_read_all()
        roster = {c.name: c.level for c in cards if c.name}
        # The avatar is the card the kit table does not know
        roster = {('星临者' if k == AVATAR else k): v for k, v in roster.items()}
        logger.info(f'[Roster] {roster}')
        current = {c.slot: ('星临者' if c.name == AVATAR else c.name) for c in cards if c.slot}
        exclude = [character_name(n) for n in parse_names(cfg.Exclude)]
        if cfg.Mode == 'custom':
            lines = [parse_names(cfg.Squad1), parse_names(cfg.Squad2), parse_names(cfg.Squad3)]
            planned = custom_squads(lines, roster, int(cfg.Squads), exclude=exclude)
        else:
            planned = plan_squads(roster, int(cfg.Squads), exclude=exclude)
        logger.attr('Planned', planned)
        # The plan takes what is strong at the present levels, a better squad that has to be raised first is named
        later = later_squads(roster, planned, int(cfg.Squads), exclude=exclude) if cfg.Mode == 'auto' else []
        for names, low in later:
            logger.info(f'Better once raised: {" · ".join(names)}, to raise: '
                        f'{", ".join(f"{n} Lv{roster[n]}" for n in low)}')
        logger.attr('Strongest', strongest_squad(roster))
        self.team_quick_close()
        if cfg.DryRun:
            logger.info('Preview only, nothing is saved')
            self.ui_goto_main()
            return

        self.team_state_save({
            'roster': roster,
            'before': {'1': [current.get(i, '') for i in (1, 2, 3)]},
            'planned': [list(s) for s in planned],
            'later': [{'names': list(names), 'raise': list(low)} for names, low in later],
        })
        done = 0
        kibo = {}
        for index, names in enumerate(planned, 1):
            if not self.team_squad_select(index) or not self.team_quick_open():
                logger.warning(f'Squad {index} could not be opened')
                continue
            filled = self.team_fill(names)
            if filled and cfg.KiboMode != 'keep':
                kibo[index] = self.team_kibo_assign(names, levels=roster)
            if filled and self.team_confirm():
                done += 1
                logger.info(f'Squad {index}: {" · ".join(names)} saved')
            else:
                logger.warning(f'Squad {index}: {names} not completed, left unsaved')
                self.team_quick_close()
        logger.info(f'{done}/{len(planned)} squads set')
        self.team_state_save({'kibo': {str(i): k for i, k in kibo.items()}, 'kibo_targets': []})
        self.team_activate_policy(cfg.ActiveSquad, planned, roster)
        self.ui_goto_main()
        if done:
            self.config.task_call('Planner')
