"""
An account behind the pages of the Grow task, for tests that compare what a run spends.

GrowSim is the game as Grow sees it, one level above the pixels: it knows the account, turns the pages on the clicks,
and answers "is this asset in sight" and "what does this area say". The task runs on it unchanged from its first page
to its last, so a faster way through the pages is compared by the account it leaves behind (tests/grow/test_spent.py).

A click takes effect after a moment, the texts of a character a moment after its portrait is marked, 装备强化 turns to
the next level 2 s after the tap: like on 2026-12-23 (production log 05:21-05:37).
"""
import copy
import random
from dataclasses import dataclass, field
from types import SimpleNamespace

import numpy as np

from module.base import base as base_module
from module.base.button import Button, ClickButton, get_button
from module.config.config import Config
from module.ocr.ocr import Ocr
from tasks.combat.keywords import CharacterKit
from tasks.daily.keywords import ActivityQuest_3, ActivityQuest_4, ActivityQuest_5
from tasks.grow import character, gear, grow
from tasks.grow.cells import Cell
from tasks.grow.character import ROSTER_PITCH, ROSTER_Y, UNI_PER_EXP
from tasks.grow.gear import GEAR_MATERIALS, GEAR_SLOT_IDS
from tasks.grow.keywords import ExpItem, Gear, GearQuality, GrowLine, Soul
from tasks.planner.model import UNI
from tasks.planner.scan import REPLACE_TAB_ASSETS, REPLACE_TAB_LABELS
from tests.sim import SimDevice

# Seconds a text read takes (05:21-05:37: 1,515 reads in 341 s) and a screenshot with the matches of its frame
OCR_COST = 0.2
SCREENSHOT_COST = 0.3
# Seconds after a click until the next page is there, the texts of another character, the next level of a piece
PAGE, TEXTS, ENHANCE = 0.8, 1.2, 2.0


@dataclass
class Who:
    name: str
    level: int
    exp: int
    kibo: int
    kibo_exp: int = 0
    hp: int = 5000
    soul: int = 0
    soul_level: int = 0
    soul_exp: int = 0
    soul_cap: int = 0
    # Slot (1 weapon .. 5 ring) -> [Gear id, level, GearQuality id]
    gear: dict = field(default_factory=dict)
    # 尤尼 the runes that can be given cost, 0 for none
    runes: int = 0


@dataclass
class Account:
    who: list
    uni: int
    # (table, id) -> count
    bag: dict
    # ExpItem id -> count
    exp_items: dict
    player_level: int = 56
    # Activity quests done: 'hero', 'soul', 'kibo'
    done: tuple = ()
    # Kibo of TeamSet's queue: [level, exp, level to reach]
    queue: list = field(default_factory=list)
    settings: dict = field(default_factory=dict)

    def summary(self):
        """
        Returns:
            dict: All that a run can change, for a JSON file
        """
        return {
            'uni': self.uni,
            'bag': {f'{table}:{ident}': n for (table, ident), n in sorted(self.bag.items())},
            'exp_items': {str(ident): n for ident, n in sorted(self.exp_items.items())},
            'who': [[w.level, w.exp, w.kibo, w.kibo_exp, w.soul_level, w.soul_exp, w.runes,
                     [w.gear[slot][1] for slot in sorted(w.gear)]] for w in self.who],
            'queue': [row[:2] for row in self.queue],
        }


class GrowSim(SimDevice):
    screenshot_cost = SCREENSHOT_COST

    def __init__(self, clock, account):
        self.account = account
        self.page = 'main'
        self.tab = 'detail'
        # Roster row marked, the one the texts are of, and when they follow
        self.row = self.texts_row = 0
        self.texts_at = 0.
        # Slot open on 装备替换 and 装备强化, 0 for the 灵子
        self.slot = 0
        self.queued = None
        self.given = {}
        self.moving_until = 0.
        self.turn = None
        self.reads = 0
        self.tabs_seen = 0
        # Refused taps and presses the account could not pay: must stay empty
        self.wrong = []
        # What a real screen does at times: the slash of a count read as a 1, the ring of the roster not told
        self.blur = self.no_ring = False
        # Taps on items in one go, and which of them the game does not take: {3} is the third of every series
        self.lost = set()
        self.series, self.tapped_at = 0, 0.
        # Taps on the roster the game does not take: {2} is the second one
        self.roster_lost = set()
        self.roster_taps = 0
        # Seconds the tabs show the character before after a tap on the roster, and the one they show
        self.follow = 0.
        self.tab_row, self.tab_at = 0, 0.
        # Everything given away, in its order
        self.spent = []
        super().__init__(clock)

    """
    State
    """

    @property
    def open_row(self):
        """Roster row of the character the tab shows, on the pages opened from it the one it showed then"""
        if self.page == 'character' and self.clock.now >= self.tab_at:
            self.tab_row = self.row
        return self.tab_row

    def right_one(self, what):
        """Something is given on the page of the character the roster marks"""
        if self.queued is None and self.open_row != self.row:
            self.wrong.append(f'{what}: row {self.row} marked, the page is of row {self.open_row}')

    @property
    def who(self) -> Who:
        return self.account.who[self.open_row]

    @property
    def shown(self) -> Who:
        if self.clock.now >= self.texts_at:
            self.texts_row = self.row
        return self.account.who[self.texts_row]

    @property
    def moving(self):
        return self.clock.now < self.moving_until

    def settle(self):
        """What a click started and is over now"""
        if self.turn is not None and self.clock.now >= self.turn[0]:
            done, self.turn = self.turn[1], None
            done()

    def go(self, page, seconds=PAGE, **state):
        def arrive():
            self.page = page
            for key, value in state.items():
                setattr(self, key, value)
        # The page opened is of the character the tab shows now
        _ = self.open_row
        self.moving_until = self.clock.now + seconds
        self.turn = self.moving_until, arrive

    @property
    def piece(self):
        return self.who.gear.get(self.slot)

    def level_items(self):
        """Items of the next level of the piece open on 装备强化, without the 尤尼, and the 尤尼"""
        ident, level, _ = self.piece
        step = Gear.find(ident).levels[level]
        return [(key[:2], key[2]) for key in step if tuple(key[:2]) != UNI], sum(k[2] for k in step if
                                                                                 tuple(k[:2]) == UNI)

    @property
    def fruit(self):
        return self.page == 'fruit'

    def fed(self):
        """What the items given go to: [line, level, exp, cap]"""
        if self.page in ('fruit', 'feed'):
            level, exp = self.queued[:2] if self.queued is not None else (self.who.kibo, self.who.kibo_exp)
            return GrowLine.kibo(), level, exp, GrowLine.kibo().level_limit(self.account.player_level)
        if self.page in ('soul', 'picker'):
            return Soul.find(self.who.soul).line, self.who.soul_level, self.who.soul_exp, self.who.soul_cap
        return GrowLine.hero(), self.who.level, self.who.exp, GrowLine.hero().level_limit(self.account.player_level)

    def give(self, item, n=1):
        line, level, exp, cap = self.fed()
        room = line.exp_to(level, exp, cap)
        exp_given = sum(ExpItem.find(i).exp * k for i, k in self.given.items())
        if exp_given < room and self.given.get(item.id, 0) < self.account.exp_items.get(item.id, 0):
            self.given[item.id] = self.given.get(item.id, 0) + n
        else:
            self.wrong.append(f'tap on {item.cn} refused')

    def use_given(self):
        line, level, exp, cap = self.fed()
        given, self.given = self.given, {}
        amount = sum(ExpItem.find(i).exp * n for i, n in given.items())
        for ident, n in given.items():
            self.account.exp_items[ident] -= n
        self.right_one(self.page)
        whose = 'queue' if self.queued is not None else self.open_row
        self.spent.append(f'{self.page} {whose} Lv{level} {exp}: ' + ', '.join(
            f'{i} x{n}' for i, n in sorted(given.items())))
        level, exp, _ = line.level_after(level, exp, amount, cap)
        if self.page == 'fruit':
            if self.queued is not None:
                self.queued[:2] = [level, exp]
            else:
                self.who.kibo, self.who.kibo_exp = level, exp
            return
        self.account.uni -= int(amount * UNI_PER_EXP)
        if self.page == 'soul':
            self.who.soul_level, self.who.soul_exp = level, exp
        else:
            self.who.level, self.who.exp = level, exp

    def cells(self, ocr_each=1):
        """list[Cell] of the page open, reading takes its time"""
        items = ExpItem.of('kibo' if self.fruit else 'hero_soul')
        out = []
        for i, item in enumerate(items):
            self.read_cost(ocr_each)
            given = self.given.get(item.id, 0)
            if given:
                self.read_cost(1)
            x = 100 * i
            out.append(Cell(item=item, count=self.account.exp_items.get(item.id, 0), given=given,
                            button=ClickButton((x, 0, x + 50, 50), name=f'GIVE_{item.id}'),
                            given_area=(x, 60, x + 50, 70), minus_area=(x, 80, x + 50, 90)))
        return out

    def read_cost(self, n):
        self.reads += n
        self.clock.tick(OCR_COST * n)

    """
    Clicks
    """

    def render(self):
        return np.zeros((720, 1280, 3), dtype=np.uint8)

    def on_click(self, button):
        self.settle()
        name = button.name
        if self.moving:
            return
        page = self.page
        if name.startswith('ROSTER_') and page == 'character':
            row = int(name.rsplit('_', 1)[1])
            self.roster_taps += 1
            if self.roster_taps in self.roster_lost:
                return
            if row < len(self.account.who):
                self.texts_row = self.row if self.clock.now >= self.texts_at else self.texts_row
                self.tab_row, self.tab_at = self.open_row, self.clock.now + self.follow
                self.row, self.texts_at = row, self.clock.now + TEXTS
        elif name in ('DETAIL_TAB', 'EQUIP_TAB', 'STAR_TAB') and page == 'character':
            self.go('character', tab=name[:-4].lower())
        elif page == 'character' and self.tab == 'detail' and name == 'CHARACTER_LEVEL_UP':
            self.go('level')
        elif page == 'character' and self.tab == 'detail' and name == 'KIBO_SPRITE':
            self.go('team')
        elif page == 'character' and self.tab == 'equip' and name == 'SOUL_SLOT':
            self.go('replace', slot=0)
        elif page == 'character' and self.tab == 'equip' and name.startswith('GEAR_SLOT_'):
            self.go('replace', slot=GEAR_SLOT_IDS[int(name[-1]) - 1])
        elif page == 'character' and self.tab == 'star' and name == 'STAR_ONE_KEY' and self.who.runes:
            self.go('star_confirm')
        elif page == 'star_confirm' and name == 'STAR_CONFIRM':
            self.right_one('runes')
            self.account.uni -= self.who.runes
            self.spent.append(f'runes {self.open_row}: {self.who.runes}')
            self.who.runes = 0
            self.go('star_result')
        elif page == 'star_confirm' and name == 'STAR_CANCEL':
            self.go('character')
        elif page == 'star_result' and name == 'POPUP_BLANK':
            self.go('character')
        elif page == 'replace' and name.startswith('REPLACE_TAB_'):
            self.go('replace', slot=int(name[-1]))
        elif page == 'replace' and name == 'SOUL_ENHANCE':
            self.go('enhance' if self.slot else 'soul')
        elif page == 'replace' and name == 'SOUL_REPLACE_BACK':
            self.go('character')
        elif page == 'enhance' and name == 'SOUL_REPLACE_BACK':
            self.go('replace')
        elif page == 'enhance' and name == 'GEAR_ENHANCE_CONFIRM':
            items, cost = self.level_items()
            self.right_one('gear')
            if self.account.uni < cost or any(self.account.bag.get(key, 0) < n for key, n in items):
                self.wrong.append(f'强化 without the materials: {self.piece}')
                return
            self.account.uni -= cost
            for key, n in items:
                self.account.bag[key] -= n
            self.piece[1] += 1
            piece = f'gear {self.open_row}/{self.slot}'
            if self.spent and self.spent[-1].startswith(f'{piece} +'):
                self.spent[-1] = f'{self.spent[-1].partition(" -> ")[0]} -> +{self.piece[1]}'
            else:
                self.spent.append(f'{piece} +{self.piece[1] - 1} -> +{self.piece[1]}')
            self.go('enhance', seconds=ENHANCE)
        elif page == 'soul' and name == 'SOUL_ADD':
            self.go('picker')
        elif page == 'soul' and name == 'SOUL_CLOSE':
            self.go('replace')
        elif page == 'soul' and name == 'SOUL_CONFIRM' and self.given:
            self.use_given()
            self.go('soul_popup')
        elif page in ('soul_popup', 'level_popup') and name == 'POPUP_BLANK':
            self.go(page.partition('_')[0])
        elif page == 'picker' and name == 'SOUL_PICKER_CLOSE':
            self.go('soul')
        elif page == 'level' and name == 'LEVEL_CONFIRM' and self.given:
            self.use_given()
            self.go('level_popup')
        elif page == 'level' and name == 'MENU_CLOSE':
            self.given = {}
            self.go('character')
        elif page == 'team' and name == 'KIBO_DETAIL':
            self.go('feed')
        elif page == 'team' and name == 'MENU_CLOSE':
            self.go('character')
        elif page == 'feed' and name == 'FEED_BUTTON':
            self.go('fruit')
        elif page == 'feed' and name == 'MENU_BACK':
            self.go('team' if self.queued is None else 'box')
        elif page == 'fruit' and name == 'FEED_CONFIRM' and self.given:
            self.use_given()
            self.go('feed')
        elif page == 'fruit' and name == 'MENU_BACK':
            self.given = {}
            self.go('feed')
        elif name.startswith('GIVE_') and page in ('level', 'picker', 'fruit'):
            self.series = self.series + 1 if self.clock.now - self.tapped_at < 0.3 else 1
            self.tapped_at = self.clock.now
            if self.series in self.lost:
                return
            self.give(ExpItem.find(int(name[5:])))
        elif name.startswith('FEED_LIST_'):
            pass

    """
    What is in sight
    """

    def visible(self, name, search=None):
        self.settle()
        if self.moving:
            return False
        page, tab = self.page, self.tab
        equip = page == 'character' and tab == 'equip'
        star = page == 'character' and tab == 'star'
        if name.startswith('TEAM_BADGE_'):
            index = int(name[-1]) - 1
            return page == 'character' and search[1] <= ROSTER_Y + ROSTER_PITCH * index <= search[3]
        if name in ('CELL_MINUS', 'SOUL_MINUS', 'FRUIT_MINUS'):
            items = ExpItem.of('kibo' if self.fruit else 'hero_soul')
            return self.given.get(items[search[0] // 100].id, 0) > 0 if search else bool(self.given)
        if name.startswith('REPLACE_TAB_'):
            label = next(label for asset, label in REPLACE_TAB_ASSETS if get_button(asset).name == name)
            return page == 'replace' and dict(REPLACE_TAB_LABELS)[self.slot] == label
        if name == 'GEAR_ENHANCE_CONFIRM':
            return page == 'enhance' and self.piece[1] < Gear.find(self.piece[0]).max_level
        return {
            'CHARACTER_CHECK': page == 'character',
            'DETAIL_TAB_ON': page == 'character' and tab == 'detail',
            'CHARACTER_LEVEL_UP': page == 'character' and tab == 'detail',
            'EQUIP_TAB_ON': equip,
            'GEAR_ONE_KEY': equip,
            'STAR_TAB_ON': star,
            'STAR_ONE_KEY': star and self.who.runes > 0,
            'STAR_CONFIRM_CHECK': page == 'star_confirm',
            'STAR_CONFIRM': page == 'star_confirm',
            'STAR_CANCEL': page == 'star_confirm',
            'STAR_RESULT': page == 'star_result',
            'SOUL_REPLACE_CHECK': page == 'replace',
            'SOUL_ENHANCE': page == 'replace' and (not self.slot or self.piece is not None),
            'SOUL_REPLACE_BACK': page in ('replace', 'enhance'),
            'REPLACE_UNEQUIP': page == 'replace' and (not self.slot or self.piece is not None),
            'GEAR_ENHANCE_CHECK': page == 'enhance',
            'SOUL_CHECK': page == 'soul',
            'SOUL_CLOSE': page == 'soul',
            'SOUL_CONFIRM': page == 'soul',
            'SOUL_ADD': page == 'soul' and not self.given,
            'SOUL_PICKER_CHECK': page == 'picker',
            'LEVEL_CHECK': page == 'level',
            'LEVEL_CONFIRM': page == 'level',
            'LEVEL_CAPPED': page == 'level' and self.fed()[1] >= self.fed()[3],
            'LEVEL_UP_POPUP': page in ('soul_popup', 'level_popup'),
            'MENU_CLOSE': page in ('level', 'team'),
            'TEAM_CHECK': page == 'team',
            'KIBO_DETAIL': page == 'team',
            'FEED_CHECK': page in ('feed',),
            'FEED_BUTTON': page == 'feed',
            'FRUIT_CHECK': page == 'fruit',
            'FEED_CONFIRM': page == 'fruit',
            'MENU_BACK': page in ('feed', 'fruit'),
            'KIBO_CHECK': page == 'box',
        }.get(name, False)

    def uni_text(self):
        uni = self.account.uni
        return str(uni) if uni < 1_000_000 else f'{uni // 1_000_000}m'

    def text(self, name, area):
        """What an area says, as the game writes it"""
        self.settle()
        who, page = self.shown, self.page
        if self.moving:
            return ''
        if page == 'character' and self.tab == 'detail':
            if name == 'OCR_CHAR_LEVEL':
                return str(who.level)
            if name == 'OCR_CHAR_EXP':
                return f'{who.exp}/{GrowLine.hero().step(who.level).exp}'
            if name in ('OCR_STAT_HP', 'OCR_STAT_ATK', 'OCR_STAT_DEF'):
                return str(who.hp if name.endswith('HP') else who.hp // 6)
            if name == 'OCR_KIBO_BADGE':
                return f'{who.kibo}乌尔' if who.kibo else ''
            if name == 'OCR_CHAR_NAME':
                return who.name
        if page == 'replace' and not self.slot:
            who = self.who
            if name == 'OCR_REPLACE_LEVEL':
                return f'Lv.{who.soul_level}/{who.soul_cap}'
            if name == 'OCR_REPLACE_EXP':
                line = Soul.find(who.soul).line
                return f'{who.soul_exp}/{line.step(who.soul_level).exp}' if who.soul_level < who.soul_cap else 'MAX'
            if name == 'OCR_REPLACE_NAME':
                return Soul.find(who.soul).cn
        if page == 'replace' and self.piece is not None:
            if name == 'OCR_GEAR_TITLE':
                return f'{Gear.find(self.piece[0]).cn}+{self.piece[1]}'
            if name == 'OCR_GEAR_QUALITY':
                return GearQuality.find(self.piece[2]).cn
        if page == 'enhance':
            top = self.piece[1] >= Gear.find(self.piece[0]).max_level
            if name == 'OCR_GEAR_LEVEL':
                return '' if top else f'{self.piece[1]:02d}'
            if name == 'OCR_GEAR_COST':
                return '' if top else str(self.level_items()[1])
            if name == 'OCR_GEAR_MATERIAL':
                items = [] if top else self.level_items()[0]
                index = GEAR_MATERIALS.index(tuple(area))
                if index >= len(items):
                    return ''
                return f'{self.account.bag.get(items[index][0], 0)}{"1" if self.blur else "/"}{items[index][1]}'
        if name in ('OCR_UNI', 'OCR_STAR_OWNED'):
            return self.uni_text()
        if page in ('level', 'soul', 'feed'):
            line, level, exp, cap = self.fed()
            exp_text = f'{exp}/{line.step(level).exp}'
            texts = {
                'level': {'OCR_PANEL_LEVEL': str(level), 'OCR_PANEL_EXP': exp_text},
                'soul': {'OCR_SOUL_LEVEL': f'{level} / {cap}', 'OCR_SOUL_EXP': exp_text},
                'feed': {'OCR_FEED_LEVEL': str(level), 'OCR_FEED_CAP': str(cap), 'OCR_FEED_EXP': exp_text},
            }[page]
            if name in texts:
                return texts[name]
        if name == 'OCR_CELL_GIVEN':
            items = ExpItem.of('kibo' if self.fruit else 'hero_soul')
            return str(self.given.get(items[area[0] // 100].id, 0))
        return ''


def grow_on(clock, monkeypatch, account):
    """
    Args:
        account (Account): Changed by the run

    Returns:
        tuple[Grow, GrowSim]: The task on the account, `main.short` is what it noted as short
    """
    sim = GrowSim(clock, account)

    def match(self, image, similarity=None, colordiff=None, search=None):
        return sim.visible(self.asset.name, search if isinstance(search, tuple) else None)

    def ocr_single_line(self, image, direct_ocr=False):
        sim.read_cost(1)
        return self.format_result(self.after_process(sim.text(self.name, self.area)))

    monkeypatch.setattr(Button, 'match', match)
    monkeypatch.setattr(Button, 'match_template', match)
    monkeypatch.setattr(Button, 'match_template_white', match)
    monkeypatch.setattr(Button, 'match_multi', lambda self, image, similarity=None, search='full': (
        [ClickButton((0, 0, 9, 9))] if sim.visible(self.asset.name) else []))
    monkeypatch.setattr(Ocr, 'ocr_single_line', ocr_single_line)
    monkeypatch.setattr(Ocr, 'detect_and_ocr', lambda self, image, direct_ocr=False: [])
    monkeypatch.setattr(base_module, 'match_image', lambda a, b, similarity=0.85: not sim.moving)
    monkeypatch.setattr(gear, 'gear_slots_unseen', lambda image: [
        i for i, slot in enumerate(GEAR_SLOT_IDS) if slot not in sim.who.gear])

    def red_pixels(image, area):
        index = [x1 for x1, *_ in GEAR_MATERIALS].index(area[0])
        items = sim.level_items()[0] if sim.visible('GEAR_ENHANCE_CONFIRM') else []
        return 99 if index < len(items) and sim.account.bag.get(items[index][0], 0) < items[index][1] else 0

    monkeypatch.setattr(gear, 'red_pixels', red_pixels)
    monkeypatch.setattr(gear, 'star_cost_uni', lambda image: sim.who.runes)
    monkeypatch.setattr(character, 'roster_selected', lambda image: None if sim.no_ring else sim.row, raising=False)
    monkeypatch.setattr(grow, 'content_level', lambda config, player_level: 0)
    monkeypatch.setattr(character, 'player_level_save', lambda config, level: None)
    monkeypatch.setattr('tasks.combat.squad_record.squad_save', lambda config, levels: None)

    main = grow.Grow(Config('template'), device=sim)
    for key, value in account.settings.items():
        monkeypatch.setattr(main.config.Grow, key, value)
    main.short = None
    monkeypatch.setattr(grow, 'grow_record', lambda config, short: setattr(main, 'short', set(short)))
    monkeypatch.setattr(main.config, 'task_call', lambda *a, **k: None)
    monkeypatch.setattr(main.config, 'task_delay', lambda *a, **k: None)

    queue = {'kibo_targets': [{'kibo': str(i), 'level': row[0], 'current_level': row[2]}
                              for i, row in enumerate(account.queue)]}
    monkeypatch.setattr('module.config.config_file.ConfigFile', lambda config, name: SimpleNamespace(
        load=lambda: copy.deepcopy(queue), save=lambda state: None))

    def ui_ensure(page, *args, **kwargs):
        name = {'page_character': 'character'}.get(page.name, page.name)
        sim.settle()
        if sim.page != name:
            clock.tick(4)
            sim.page, sim.tab, sim.turn, sim.moving_until = name, 'detail', None, 0.

    def kibo_queue_enter(row):
        clock.tick(20)
        sim.queued = account.queue[int(row['kibo'])]
        sim.page = 'feed'
        return True

    leave = main.kibo_leave

    def kibo_leave():
        leave()
        sim.queued = None

    def kibo_box_enter():
        clock.tick(8)
        sim.queued, sim.page = [70, 0, 70], 'feed'

    monkeypatch.setattr(main, 'ui_ensure', ui_ensure)
    monkeypatch.setattr(main, 'ui_goto_main', lambda: clock.tick(4))
    monkeypatch.setattr(main, 'player_level_get', lambda: clock.tick(4) or account.player_level)
    monkeypatch.setattr(main, 'activity_tab_set', lambda tab: clock.tick(2))
    monkeypatch.setattr(main, 'activity_sweep', lambda tab: clock.tick(28) or [
        SimpleNamespace(quest=quest, state='claimed' if kind in account.done else 'doing')
        for kind, quest in (('hero', ActivityQuest_3), ('soul', ActivityQuest_4), ('kibo', ActivityQuest_5))])
    monkeypatch.setattr(main, 'level_cells', sim.cells)
    monkeypatch.setattr(main, 'soul_cells', sim.cells)
    monkeypatch.setattr(main, 'fruit_cells', lambda: sim.cells(2))
    monkeypatch.setattr(main, 'kibo_queue_enter', kibo_queue_enter)
    monkeypatch.setattr(main, 'kibo_leave', kibo_leave)
    monkeypatch.setattr(main, 'kibo_box_enter', kibo_box_enter)
    return main, sim


def grow_run(main):
    """The task without the scheduler around it"""
    run = type(main).run
    getattr(run, '__wrapped__', run)(main)


"""
Accounts
"""


def crystals(*counts):
    return {item.id: n for item, n in zip(ExpItem.of('hero_soul'), counts)}


def fruits(*counts):
    return {item.id: n for item, n in zip(ExpItem.of('kibo'), counts)}


def common(**counts):
    return {('common_item', int(key[1:])): n for key, n in counts.items()}


def morning():
    """The account of 2026-12-23 05:21, all of the strength settings on"""
    epic, fine = 4, 3
    return Account(
        who=[
            Who('源千代', 80, 0, 80, hp=12024, soul=10021, soul_level=80, soul_cap=80, gear={
                1: [1372211, 1, epic], 2: [1371711, 2, fine], 3: [1371811, 2, fine], 4: [1371911, 9, fine],
                5: [1372011, 12, fine]}),
            Who('兰香子', 80, 0, 80, hp=8325, soul=10216, soul_level=80, soul_cap=80, runes=10000, gear={
                1: [1468811, 2, fine], 2: [1370511, 8, epic], 3: [1370611, 12, epic], 4: [1370711, 12, epic],
                5: [1370811, 1, epic]}),
            Who('路人', 80, 0, 80, hp=8914, soul=10253, soul_level=80, soul_cap=80, gear={
                1: [1372411, 1, epic], 2: [1371711, 2, fine], 3: [1371011, 1, epic], 4: [1371511, 1, epic],
                5: [1372011, 10, epic]}),
            Who('末音', 70, 1050, 70), Who('涂山小玉', 70, 164, 70), Who('莉莉', 70, 214, 70), Who('枫糖', 34, 0, 30),
        ],
        uni=1_500_000,
        bag=common(_302012=20579, _302023=613, _1720002=161, _302020=2798, _302026=803, _302018=836, _1600032=132,
                   _302019=15484, _302015=650, _1720001=684, _1600033=39, _302025=8376, _302011=795, _302022=953,
                   _302024=8830, _1720003=154, _1600034=27, _1720004=100, _1600035=23, _1600031=48) | {
            ('currency', 700): 7587, ('currency', 701): 479, ('currency', 702): 2221, ('currency', 704): 12705,
            ('currency', 706): 3847},
        exp_items={**crystals(87, 60, 40, 145), **fruits(34, 9, 20, 0)},
        queue=[[56, 400, 70]],
        settings={'TeamGear': True, 'TeamSoul': True, 'TeamStar': True},
    )


def random_account(seed):
    """Any account: levels, stocks and settings from rich to nothing, so that every stop of the run is met"""
    rng = random.Random(seed)
    pick = rng.choice
    kits = [k for k in CharacterKit.all() if k.cn != '星临者' and len(k.cn) > 1]
    souls = sorted(Soul.instances.values(), key=lambda s: s.id)
    pieces = {slot: [g for g in sorted(Gear.instances.values(), key=lambda g: g.id)
                     if g.slot == slot and g.max_level > 3] for slot in range(1, 6)}
    player_level = rng.randint(25, 60)
    cap = GrowLine.hero().level_limit(player_level)
    kibo_cap = GrowLine.kibo().level_limit(player_level)
    who = []
    for i, kit in enumerate(rng.sample(kits, 7)):
        level = pick([cap, cap, max(cap - rng.randint(0, 9), 1)]) if i < 3 else rng.randint(1, cap)
        soul = pick(souls)
        soul_cap = pick([30, 40, 50, 60, 70, 80])
        soul_level = pick([soul_cap, max(soul_cap - rng.randint(0, 9), 1)])
        step = GrowLine.hero().step(level).exp
        soul_step = soul.line.step(soul_level).exp
        gears = {}
        for slot in range(1, 6):
            piece = pick(pieces[slot])
            gears[slot] = [piece.id, min(pick([0, 1, 2, 4, 7, 9, 12, 15]), piece.max_level), rng.randint(2, 5)]
        who.append(Who(
            kit.cn, level, rng.randrange(max(step, 1)) if level < cap else 0,
            pick([kibo_cap, max(kibo_cap - rng.randint(0, 6), 1)]), hp=rng.randint(2000, 12000), soul=soul.id,
            soul_level=soul_level, soul_exp=rng.randrange(max(soul_step, 1)) if soul_level < soul_cap else 0,
            soul_cap=soul_cap, gear=gears, runes=pick([0, 0, 4000, 10000])))
    items = sorted({(table, ident) for group in pieces.values() for g in group for step in g.levels
                    for table, ident, _ in step if (table, ident) != UNI})
    rich = pick([0.02, 0.2, 1, 5])
    return Account(
        who=who,
        uni=pick([101_000, 130_000, 400_000, 999_000, 1_030_000, 3_000_000]),
        bag={key: int(rng.randint(0, 600) * rich) for key in items},
        exp_items={
            **crystals(*(rng.randint(0, 60) for _ in range(4))), **fruits(*(rng.randint(0, 30) for _ in range(4)))},
        player_level=player_level,
        done=tuple(k for k in ('hero', 'soul', 'kibo') if rng.random() < 0.3),
        queue=[[rng.randint(1, kibo_cap), 0, rng.randint(1, kibo_cap)] for _ in range(rng.randint(0, 2))],
        settings={
            'TeamGear': rng.random() < 0.8, 'TeamSoul': rng.random() < 0.8, 'TeamStar': rng.random() < 0.7,
            'GearOrder': pick(['guide', 'guide', 'all']), 'GearEquip': pick(['empty', 'empty', 'keep']),
            'TeamLevel': rng.random() < 0.8, 'TeamKibo': rng.random() < 0.8, 'DailyQuest': rng.random() < 0.8,
            'UniReserve': pick([0, 100_000, 100_000, 500_000]), 'CrystalReserve': pick([0, 2, 10]),
            'TargetLevel': pick([0, 0, cap, 40]),
        },
    )
