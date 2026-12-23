import os

import numpy as np
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from tasks.base.ui import UI
from tasks.grow.keywords import ExpItem
from tasks.home.keywords import HomeSeed
from tasks.item.icon import (
    SCALE_BAG, SCALE_HOME_STRIP, ItemIcon, grid_cells, item_find, item_find_grid, item_icon)
from tasks.item.keywords import Item
from tasks.planner.stock import is_cell_visible

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BAG_GRID = (100, 130, 900, 680)
SEED_STRIP = (60, 550, 1160, 680)
# 原初水滴 and the expiring 凝萃原初水滴
POTION = ItemIcon(Item.find(100000))
POTION_EXPIRING = ItemIcon(Item.find(100010))


def seed_icons():
    """One icon per kind of seed, the qualities of a seed share its picture"""
    icons = {}
    for seed in HomeSeed.all():
        item = Item.find_or_none(seed.seed_item)
        if item is not None and item.icon_file:
            icons.setdefault(item.icon, ItemIcon(item))
    return list(icons.values())


class TestItemIcon:
    @image('item/bag.webp')
    def test_potions_in_bag(self, main: UI):
        found = item_find(main.device.image, [POTION, POTION_EXPIRING], BAG_GRID, SCALE_BAG)
        # third and fourth cell of the first row
        x1, y1, x2, y2 = found[POTION].area
        assert 305 <= x1 and x2 <= 403 and 138 <= y1 and y2 <= 225
        x1, y1, x2, y2 = found[POTION_EXPIRING].area
        assert 405 <= x1 and x2 <= 503 and 138 <= y1 and y2 <= 225

    @image('item/seed_warehouse.webp')
    def test_no_potion_among_seeds(self, main: UI):
        assert not item_find(main.device.image, [POTION, POTION_EXPIRING], SEED_STRIP, SCALE_HOME_STRIP)

    @image('item/seed_warehouse.webp')
    def test_seeds(self, main: UI):
        found = item_find(main.device.image, seed_icons(), SEED_STRIP, SCALE_HOME_STRIP)
        # from left to right: 金麦, 丰盈玉米, 新月薯, 狼椒
        names = [icon.item.cn for icon, _ in sorted(found.items(), key=lambda kv: kv[1].area[0])]
        assert names[:4] == ['普通金麦种子', '普通丰盈玉米种子', '普通新月薯种子', '普通狼椒种子']
        wheat = ItemIcon(Item.find(310001)).find(main.device.image, SEED_STRIP, SCALE_HOME_STRIP)
        assert 72 <= wheat.area[0] and wheat.area[2] <= 176


class TestBagGrid:
    """The bag by its cells: what the search of the whole grid finds, without that search"""
    FRAMES = ('planner/bag_sub_2.webp', 'planner/bag_sub_2_scroll.webp', 'planner/bag_sub_2_down.webp')

    @staticmethod
    def frame(name):
        return image_load(os.path.join(ROOT, 'collection', name))

    def test_cells(self):
        full = grid_cells(self.frame(self.FRAMES[0]), BAG_GRID)
        assert len({x for x, _ in full}) == 8 and len({y for _, y in full}) >= 4
        # Five boxes only
        assert len(grid_cells(self.frame('planner/bag_sub_1.webp'), BAG_GRID)) < len(full)
        assert grid_cells(np.zeros((720, 1280, 3), np.uint8) + 128, BAG_GRID) == []

    def test_same_as_the_whole_search(self):
        items = [item_icon(exp.item_keyword) for exp in ExpItem.instances.values() if exp.item_keyword.icon_file]
        seen = 0
        for name in self.FRAMES:
            image = self.frame(name)
            new = item_find_grid(image, items, BAG_GRID)
            old = item_find(image, items, BAG_GRID, SCALE_BAG)
            visible = {icon: button.area for icon, button in old.items() if is_cell_visible(button)}
            assert {icon: b.area for icon, b in new.items() if is_cell_visible(b)} == visible
            seen += len(visible)
        assert seen >= 4

    def test_same_similarity(self):
        image = self.frame(self.FRAMES[0])
        items = [item_icon(exp.item_keyword) for exp in ExpItem.instances.values() if exp.item_keyword.icon_file]
        for icon, button in item_find_grid(image, items, BAG_GRID).items():
            x1, y1, x2, y2 = button.area
            sim, where = icon.match(image, (x1 - 12, y1 - 12, x2 + 12, y2 + 12), SCALE_BAG)
            new, area = icon.match_at(image, ((x1 + x2) // 2, (y1 + y2) // 2), SCALE_BAG)
            assert abs(sim - new) < 1e-4 and tuple(area) == tuple(where)
