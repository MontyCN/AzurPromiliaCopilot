from collections import deque

import cv2
import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from module.config.config import Config
from tasks.home.home import Home
from tasks.home.keywords import HomeTechnology
from tasks.home.tech import TECH_AREA, TECH_DRAG, TECH_TAB_DOTS, TECH_TABS, red_dots, tech_rank
from tests.sim import SimDevice


class TestTech:
    def test_rank(self):
        rank = tech_rank(49, 59)
        # every node of the trees is ranked, the unlocks of the main lines before the buffs they lead to
        assert len(rank) >= 90
        assert rank['作坊丰产I'] < rank['手工工艺改良I']

    @image('home/tech_tree.webp')
    def test_big_node(self, main: Home):
        assert main.tech_points() == 30
        # the badge of 作坊丰产I; the red apple of 野果鉴别 is no badge
        assert red_dots(main.device.image, TECH_AREA) == [(1130, 312)]
        assert main.tech_tab_dot(1) and main.tech_tab_dot(2) and main.tech_tab_dot(3)
        x1, y1, x2, y2 = main.tech_dots()[0].area
        # inside the big node
        assert 1035 < x1 < x2 < 1165 and 295 < y1 < y2 < 445

    @image('home/tech_tree_small.webp')
    def test_small_nodes(self, main: Home):
        buttons = main.tech_dots()
        assert len(buttons) == 2
        for button, (top, bottom) in zip(sorted(buttons, key=lambda b: b.area[1]), ((222, 258), (398, 434))):
            x1, y1, x2, y2 = button.area
            # inside the pills of 采矿减耗I and 手工工艺改良I
            assert 765 < x1 < x2 < 935 and top < y1 < y2 < bottom

    @image('home/tech_panel.webp')
    def test_panel_right(self, main: Home):
        assert main.tech_panel_open()
        assert main.tech_open(main.tech_dots()[0] if main.tech_dots() else None).cn == '作坊丰产I'

    @image('home/tech_panel_left.webp')
    def test_panel_left(self, main: Home):
        # a node on the right half opens its panel on the left
        assert main.tech_panel_open()
        assert main.tech_open(None).cn == '采矿减耗I'


@image('home/tech_page_flowers.webp')
def test_tech_landing_found_over_any_home_background(main: Home):
    """12-21 user report: the 家园心得 title over blue flowers scored 0.73; the 工业 card label still finds the page."""
    from assets.home.tech.asset import TECH_CHECK
    assert main.appear(TECH_CHECK)


@image('home/tech_tree.webp')
def test_tech_landing_check_not_on_the_tree(main: Home):
    from assets.home.tech.asset import TECH_CHECK
    assert not main.appear(TECH_CHECK)


class SimTrees(SimDevice):
    """
    The three trees, 3000 px long, `nodes` are the learnable ones: name -> (tab, x, y) of its red dot.
    """

    def __init__(self, clock, nodes, points, offset=1200):
        self.base = image_load('collection/home/tech_tree.webp')
        self.trees = {}
        rng = np.random.default_rng(7)
        for tab in TECH_TABS:
            picture = rng.integers(120, 200, size=(155, 750), dtype=np.uint8)
            self.trees[tab] = cv2.cvtColor(np.repeat(np.repeat(picture, 4, 0), 4, 1), cv2.COLOR_GRAY2RGB)
        self.nodes, self.points, self.offset, self.tab = dict(nodes), points, offset, 1
        self.learnt = []
        super().__init__(clock)

    def render(self):
        image = self.base.copy()
        x1, y1, x2, y2 = TECH_AREA
        tree = self.trees[self.tab].copy()
        for tab, x, y in self.nodes.values():
            if tab == self.tab:
                cv2.circle(tree, (x, y), 5, (217, 110, 111), -1)
        image[y1:y2, x1:x2] = tree[:y2 - y1, self.offset:self.offset + x2 - x1]
        for tab, button in TECH_TABS.items():
            bx1, by1, bx2, by2 = button.area
            image[by1:by2, bx1:bx2] = (234, 198, 181) if tab == self.tab else (239, 232, 225)
            dx1, dy1, dx2, dy2 = TECH_TAB_DOTS[tab]
            image[dy1:dy2, dx1:dx2] = (239, 232, 225)
            if any(n[0] == tab for n in self.nodes.values()):
                cv2.circle(image, ((dx1 + dx2) // 2, (dy1 + dy2) // 2), 5, (217, 110, 111), -1)
        return image

    def on_click(self, button):
        for tab, other in TECH_TABS.items():
            if button == other:
                # the tree opens where the game likes to, not at its start
                self.tab, self.offset = tab, 1500

    def on_drag(self, p1, p2):
        self.offset = int(np.clip(self.offset + p1[0] - p2[0], 0, 3000 - (TECH_AREA[2] - TECH_AREA[0])))

    def node_at(self, button):
        x = (button.area[0] + button.area[2]) / 2 + 60 - TECH_AREA[0] + self.offset
        y = (button.area[1] + button.area[3]) / 2 - 14 - TECH_AREA[1]
        for name, (tab, nx, ny) in self.nodes.items():
            if tab == self.tab and abs(nx - x) < 8 and abs(ny - y) < 8:
                return HomeTechnology.find(name)
        return None


class TestWalk:
    NODES = {'矿渣回收II': (3, 700, 300), '卡片回收II': (3, 2700, 200), '星辉凝聚增效II': (1, 1700, 300)}

    @pytest.fixture
    def trees(self, clock, monkeypatch):
        def make(nodes, points):
            device = SimTrees(clock, nodes, points)
            main = Home(Config('template', task='Home'), device=device)
            device.screenshot()
            opened = []

            def learn(tech):
                device.points -= 1
                device.learnt.append(tech.cn)
                del device.nodes[tech.cn]
                return True

            monkeypatch.setattr(main, 'ui_ensure', lambda page: None)
            monkeypatch.setattr(main, 'tech_points', lambda: device.points)
            monkeypatch.setattr(main, 'tech_open', lambda button: opened.append(button) or device.node_at(button))
            monkeypatch.setattr(main, 'tech_panel_close', lambda: None)
            monkeypatch.setattr(main, 'tech_learn_node', learn)
            return main, device, opened
        return make

    def test_no_points(self, trees):
        # nothing to spend: the page is read and left, it was walked from end to end every day
        main, device, _ = trees(self.NODES, 0)
        assert main.tech() == 0
        assert device.drags == [] and device.clicks == []

    def test_learn(self, trees):
        # 12-23: 109 drags and 9.4 min for two nodes
        main, device, opened = trees(self.NODES, 2)
        assert main.tech() == 2
        assert len(device.learnt) == 2 and device.points == 0
        # 农牧 has no dot, it is not opened
        assert [str(b) for b in device.clicks].count('TECH_TAB_2') == 0
        # each node once to see what it is, the chosen ones again
        assert len(opened) == 5
        # 12-23 04:39: nodes opened twice left their clicks in the record, the next click of Home raised
        # GameTooManyClickError and it broke off before the farm, the feeding and the orders
        assert set(map(str, opened)) <= set(device.records_removed)
        assert len(device.drags) <= 35

    def test_all(self, trees):
        # more points than nodes: learnt on the way
        main, device, _ = trees(self.NODES, 20)
        assert main.tech() == 3 and device.nodes == {}

    def test_place_is_kept(self, trees):
        main, device, _ = trees(self.NODES, 2)
        TECH_DRAG.offset = None
        assert main.tech_place(3, 0) and device.offset == 0
        assert main.tech_place(3, 1400) and abs(device.offset - 1400) <= 40
        assert abs(TECH_DRAG.offset - device.offset) <= 3


def test_nodes_opened_leave_the_click_record(clock, monkeypatch):
    """
    12-23 04:39: two nodes opened on two walks left 6 clicks each in the record, the next click of Home raised
    GameTooManyClickError and it broke off before the farm, the feeding and the orders.
    """
    from module.base.button import ClickButton
    from module.device.device import Device
    from tasks.home import tech as module
    device = SimDevice(clock)
    record = Device.__new__(Device)
    record.click_record = deque(maxlen=30)
    device.on_click = lambda button: (record.click_record_add(button), record.click_record_check())
    device.click_record_remove = record.click_record_remove
    main = Home(Config('template', task='Home'), device=device)
    nodes = [ClickButton((x, 367, x + 10, 377), name=f'TECH_NODE_{x}_367') for x in (1111, 612)]
    techs = {b.name: HomeTechnology.find(n) for b, n in zip(nodes, ('矿渣回收II', '卡片回收II'))}

    def tech_open(button):
        # a slow page takes three taps
        for _ in range(3):
            device.click(button)
        return techs[button.name]

    monkeypatch.setattr(main, 'tech_place', lambda tab, offset: True)
    monkeypatch.setattr(main, 'tech_tab_selected', lambda tab: tab == 2)
    monkeypatch.setattr(module.TECH_DRAG, 'offset', None)
    monkeypatch.setattr(main, 'tech_tab_dot', lambda tab: tab == 2)
    monkeypatch.setattr(main, 'tech_dots', lambda: nodes)
    monkeypatch.setattr(main, 'tech_open', tech_open)
    monkeypatch.setattr(main, 'tech_panel_close', lambda: device.click(module.TECH_PANEL_CLOSE))
    monkeypatch.setattr(module.TECH_DRAG, 'drag', lambda main: False)
    for _ in range(6):
        assert main.tech_walk()[1] == 0
    device.click(ClickButton((1230, 40, 1240, 50), name='MENU_BACK'))
    assert list(record.click_record) == ['MENU_BACK']
