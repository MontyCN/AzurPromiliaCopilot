from collections import deque
from types import SimpleNamespace

from alasio.testing.screenshot import image

from tasks.home.home import Home
from tasks.home.tech import TECH_AREA, red_dots, tech_rank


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


def test_nodes_opened_leave_the_click_record(clock, monkeypatch):
    """
    12-23 04:39: two nodes opened on two walks left 6 clicks each in the record, the next click of Home raised
    GameTooManyClickError and it broke off before the farm, the feeding and the orders.
    """
    from module.base.button import ClickButton
    from module.config.config import Config
    from module.device.device import Device
    from tasks.home import tech as module
    from tests.sim import SimDevice
    device = SimDevice(clock)
    record = Device.__new__(Device)
    record.click_record = deque(maxlen=30)
    device.on_click = lambda button: (record.click_record_add(button), record.click_record_check())
    device.click_record_remove = record.click_record_remove
    main = Home(Config('template', task='Home'), device=device)
    nodes = [ClickButton((x, 367, x + 10, 377), name=f'TECH_NODE_{x}_367') for x in (1111, 612)]
    seen = {}

    def tech_open(button):
        # a slow page takes three taps
        for _ in range(3):
            device.click(button)
        return seen.setdefault(button.name, SimpleNamespace(cn=button.name))

    monkeypatch.setattr(main, 'tech_tab', lambda tab: None)
    monkeypatch.setattr(main, 'tech_tab_dot', lambda tab: tab == 2)
    monkeypatch.setattr(main, 'tech_dots', lambda: nodes)
    monkeypatch.setattr(main, 'tech_open', tech_open)
    monkeypatch.setattr(main, 'tech_panel_close', lambda: device.click(module.TECH_PANEL_CLOSE))
    monkeypatch.setattr(module.TECH_DRAG, 'drag', lambda main: False)
    for _ in range(6):
        assert main.tech_walk()[1] == 0
    device.click(ClickButton((1230, 40, 1240, 50), name='MENU_BACK'))
    assert list(record.click_record) == ['MENU_BACK']
