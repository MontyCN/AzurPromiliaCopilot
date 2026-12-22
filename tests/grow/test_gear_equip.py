import os

import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from assets.grow.gear.asset import GEAR_ONE_KEY
from assets.grow.soul.asset import SOUL_REPLACE_BACK
from module.config.config import Config
from tasks.grow.gear import GEAR_SLOT_IDS, GEAR_SLOTS, gear_slots_unseen
from tasks.grow.grow import Grow
from tasks.grow.keywords import Gear
from tasks.planner.model import GearState
from tests.sim import SimDevice

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestSlots:
    @image('grow/gear_tab.webp')
    def test_filled(self, main: Grow):
        assert gear_slots_unseen(main.device.image) == []

    @image('planner/jp_gear_tab.webp')
    def test_bright_weapon(self, main: Grow):
        assert gear_slots_unseen(main.device.image) == []

    @image('grow/gear_tab_empty.webp')
    def test_empty(self, main: Grow):
        assert gear_slots_unseen(main.device.image) == [0, 1, 2, 3, 4]

    @image('grow/gear_tab_fading.webp')
    def test_fading(self, main: Grow):
        assert gear_slots_unseen(main.device.image) == [1, 3, 4]


def frame(name):
    return image_load(os.path.join(ROOT, 'collection', name))


class GearSim(SimDevice):
    """The tab 装备, a slot opens 装备替换 with `replace` (卸下: in use, 装备: empty)"""

    def __init__(self, clock, tab, replace):
        self.frames = {'tab': frame(tab), 'replace': frame(replace)}
        self.page = 'tab'
        super().__init__(clock)

    def render(self):
        return self.frames[self.page]

    def on_click(self, button):
        if button in GEAR_SLOTS:
            self.page = 'replace'
        elif button.name == SOUL_REPLACE_BACK.name:
            self.page = 'tab'


def grow(clock, monkeypatch, tab, replace):
    main = Grow(Config('template'), device=GearSim(clock, tab, replace))
    monkeypatch.setattr(main, 'gear_tab_enter', lambda row: None)
    pressed = []
    monkeypatch.setattr(main, 'gear_one_key', pressed.append)
    return main, pressed


FULL, EMPTY = 'grow/gear_tab.webp', 'grow/gear_tab_empty.webp'
IN_USE, OFFERED = 'grow/gear_replace.webp', 'planner/soul_replace_empty.webp'


class TestGearEquip:
    @pytest.mark.parametrize('mode, tab, replace, expected', [
        ('empty', FULL, IN_USE, []),
        ('empty', EMPTY, OFFERED, [2]),
        # the tab shows no piece, 装备替换 has one to take off: a misread, the gear stays
        ('empty', EMPTY, IN_USE, []),
        # nothing in the bag for the slot: neither button
        ('empty', EMPTY, 'grow/gear_enhance.webp', []),
        ('one_key', FULL, IN_USE, [2]),
        ('keep', EMPTY, OFFERED, []),
    ])
    def test_modes(self, clock, monkeypatch, mode, tab, replace, expected):
        main, pressed = grow(clock, monkeypatch, tab, replace)
        monkeypatch.setattr(main.config.Grow, 'GearEquip', mode)
        if replace == 'grow/gear_enhance.webp':
            monkeypatch.setattr(main, 'gear_leave', lambda: setattr(main.device, 'page', 'tab'))
        main.gear_equip(2)
        assert pressed == expected
        assert main.device.page == 'tab'
        assert GEAR_ONE_KEY not in main.device.clicks

    def test_default(self):
        assert Config('template').Grow.GearEquip == 'empty'


class TestGearOrder:
    """GearOrder guide: who is raised, how far, and what is kept for a piece before it"""
    RING, ICE_WEAPON = 1372011, 1468811

    def run(self, clock, monkeypatch, short=()):
        """
        Args:
            short (dict[tuple[int, int], tuple]): (row, slot on the tab) -> (level it stops at, cells short there)

        Returns:
            list[tuple[int, int, int, int]]: (row, slot on the tab, level before, level after) of each piece opened
        """
        main, _ = grow(clock, monkeypatch, FULL, IN_USE)
        ring, weapon = Gear.find(self.RING), Gear.find(self.ICE_WEAPON)
        worn = {0: ('兰香子', (GearState(1, weapon.id, 0), GearState(5, ring.id, 7))),
                1: ('源千代', (GearState(5, ring.id, 0),))}
        levels = {(row, GEAR_SLOT_IDS.index(p.slot)): p.level for row, (_, gear) in worn.items() for p in gear}
        monkeypatch.setattr(main, 'character_enter', lambda: None)
        monkeypatch.setattr(main, 'roster_team_rows', lambda: [0, 1])
        monkeypatch.setattr(main, 'gear_equip', lambda row: None)
        monkeypatch.setattr(main, 'grow_gear_read', lambda rows: worn)
        opened = []

        def enhance(row, slot, uni_reserve, max_levels=15, goal=None, gear=None):
            level = before = levels[row, slot]
            stop, cells = dict(short).get((row, slot), (99, ()))
            while level < goal:
                items = main.gear_level_items(gear, level)
                if main.gear_items_short.intersection(items):
                    break
                if level >= stop:
                    main.gear_items_short.update(items[i] for i in cells)
                    break
                level += 1
            levels[row, slot] = level
            opened.append((row, slot, before, level))
            return level - before

        monkeypatch.setattr(main, 'gear_enhance', enhance)
        main.grow_team_gear(55)
        return opened

    def test_order(self, clock, monkeypatch):
        # Slots on the tab: 2 the weapon, 4 the ring. 源千代 deals the damage: her ring to +8, 兰香子's to +8, then the
        # rest: 兰香子's weapon and ring to their end; the ring of 行旅磨锋 is none 源千代 keeps, it stays at +8
        assert self.run(clock, monkeypatch) == [(1, 4, 0, 8), (0, 4, 7, 8), (0, 2, 0, 15), (0, 4, 8, 12)]

    def test_short_item_is_kept(self, clock, monkeypatch):
        # 源千代's ring is short of 普通的灵粹 at +1: 兰香子's weapon may not take it, her ring needs a higher one
        opened = self.run(clock, monkeypatch, {(1, 4): (1, (0,))})
        assert opened == [(1, 4, 0, 1), (0, 4, 7, 8), (0, 2, 0, 0), (0, 4, 8, 12)]

    def test_plan_only_reads(self, clock, monkeypatch):
        main, _ = grow(clock, monkeypatch, FULL, IN_USE)
        ring = GearState(5, self.RING, 8)
        monkeypatch.setattr(main, 'grow_gear_read', lambda rows: {3: ('兰香子', (ring,)), 0: ('源千代', (ring,))})
        # 源千代's ring is where it is to stay, 兰香子's goes on to its end
        assert main.grow_gear_plan([0, 3], 55) == [(3, ring, 12)]
        assert main.device.clicks == []

    def test_unread_piece_stays(self, clock, monkeypatch):
        # A slot that is empty or was not read has the gear 0
        main, _ = grow(clock, monkeypatch, FULL, IN_USE)
        ring = GearState(5, self.RING, 8)
        worn = {3: ('兰香子', (GearState(1, 0), ring)), 0: ('源千代', (ring,))}
        monkeypatch.setattr(main, 'grow_gear_read', lambda rows: worn)
        assert main.grow_gear_plan([0, 3], 55) == [(3, ring, 12)]

    @image('grow/gear_enhance_short.webp')
    def test_cells_are_the_items(self, main: Grow):
        # The cells on 装备强化 are the items of the level in their order: the second one is short, 15/16
        main.gear_enhance_affordable(uni_reserve=100000)
        assert main.gear_cells_short == [1]
        items = main.gear_level_items(Gear.find(self.RING), 2)
        assert [item[1] for item in items] == [1600031, 302013, 702]
        # At the highest level, or for a piece that was not read, there are none
        ring = Gear.find(self.RING)
        assert main.gear_level_items(ring, ring.max_level) == []
        assert main.gear_level_items(None, 3) == []
