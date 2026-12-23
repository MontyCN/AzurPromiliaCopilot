"""
The production panel (tasks/home/panel.py) driven through its loops on the frames of the live panels: the cooking pot
on 近期 and on 全部, the card of a product at the quantities 29 and 1, the input box of Android.
"""
import os

import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot_device import ScreenshotDevice

from module.base.button import ClickButton
from module.base.lang import set_game_lang
from module.config.config import Config
from tasks.home.cook import COOK_TAB_ALL, COOK_TABS, HomeCook
from tasks.home.keywords import HomeBuilding
from tasks.home.panel import PANEL_RECIPE_TAPS, PANEL_RECIPES, PanelTabs, ProductionPanel
from tests.sim import SimDevice

FOLDER = os.path.join(os.path.dirname(__file__), '..', '..', 'collection', 'home')


def frame(name):
    return image_load(os.path.join(FOLDER, f'{name}.webp'))


class SimCook(SimDevice):
    """
    The pot: on 近期 with 小份波波饼 selected (cook_idle), on 全部 with 玉米煎饼 selected (cook_tab_all); a tap on a
    tab shows it, a tap on the cell of 小份波波饼 selects it.
    """

    def __init__(self, clock, tab=0):
        self.tab = tab
        self.biscuit = tab == 0
        self.frames = {'idle': frame('cook_idle'), 'all': frame('cook_tab_all')}
        super().__init__(clock)

    def render(self):
        # cook_idle is the only frame with 小份波波饼 on the card, its tab is 近期
        return self.frames['idle' if self.biscuit else 'all']

    def on_click(self, button):
        if button.name == 'PANEL_TAB_1':
            self.tab, self.biscuit = 1, False
        elif button.name == 'PANEL_TAB_0':
            self.tab, self.biscuit = 0, True
        elif button.name == 'RECIPE_小份波波饼':
            self.biscuit = True


class SimCard(SimDevice):
    """
    The card of a product: 29 typed into it (produce_quantity_29), MIN sets 1 (produce_stove, 细碎的星结之辉 that
    needs 1 element particle and 15 of a material); the field opens the input box, the text typed is shown.
    """

    def __init__(self, clock, quantity=29):
        self.quantity = quantity
        self.ime = False
        self.frames = {29: frame('produce_quantity_29'), 1: frame('produce_stove')}
        super().__init__(clock)

    def render(self):
        if self.ime:
            # the input box covers the game
            return np.zeros((720, 1280, 3), dtype=np.uint8)
        return self.frames[self.quantity]

    def on_click(self, button):
        if button.name == 'PANEL_MIN':
            self.quantity = 1
        elif button.name == 'PANEL_QUANTITY':
            self.ime = True

    def is_ime_shown(self):
        return self.ime

    def input_text(self, text, name='INPUT_TEXT', clear=True):
        super().input_text(text, name)
        self.quantity = int(text) if int(text) in self.frames else self.quantity
        self.ime = False


class SimQuality(SimDevice):
    """
    The card of a flour on 优先低品质食材 (mill_card_corn), the switch beside it turns it over: 高 drawn as another
    text, read from what the frame says.
    """

    def __init__(self, clock, name='mill_card_corn', switch=True):
        self.high = False
        self.switch = switch
        self.frame = frame(name)
        super().__init__(clock)

    def render(self):
        return self.frame

    def on_click(self, button):
        x, y = button.area.center()
        # live 12-22: the words turn it over, the round icon (966 to 984) and the empty place beside it do nothing
        if self.switch and 860 <= x <= 955 and 365 <= y <= 383:
            self.high = not self.high


class SimRecipes(SimDevice):
    """
    A grid of recipes longer than the panel, put together from two of them; a tap on a cell shows its card
    """

    def __init__(self, clock):
        self.frame = frame('produce_quantity_29')
        x1, y1, x2, y2 = PANEL_RECIPES.area
        self.content = np.concatenate([self.frame[y1:606, x1:x2], frame('produce_saddle_busy')[y1:y2, x1:x2]])
        self.offset = 0
        self.card = ''
        self.dead = False
        super().__init__(clock)

    def render(self):
        x1, y1, x2, y2 = PANEL_RECIPES.area
        image = self.frame.copy()
        image[y1:y2, x1:x2] = self.content[self.offset:self.offset + y2 - y1]
        return image

    def on_click(self, button):
        if button.name.startswith('RECIPE_') and not self.dead:
            self.card = button.name[len('RECIPE_'):]

    def on_drag(self, p1, p2):
        end = len(self.content) - (PANEL_RECIPES.area[3] - PANEL_RECIPES.area[1])
        self.offset = min(max(self.offset + p1[1] - p2[1], 0), end)


def panel(device):
    return ProductionPanel(Config('template'), device=device)


def names(device):
    return [str(getattr(b, 'name', b)) for b in device.clicks]


class TestCookTabLayout:
    def test_with_recent(self):
        for screenshot in ('cook_idle', 'cook_tab_all'):
            main = HomeCook(Config('template'), device=ScreenshotDevice(frame(screenshot)))
            assert main.cook_tab_layout() == (5, 1)

    def test_without_recent(self):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        # The first of four tabs is centred at x=441.
        image[130:150, 431:451] = (255, 140, 40)
        main = HomeCook(Config('template'), device=ScreenshotDevice(image))
        assert PanelTabs(4).get(main) == 0
        assert main.cook_tab_layout() == (4, 0)

    def test_without_recent_wide_orange_pill_overlap(self):
        # 84px-wide orange pill centred on 4-tab slot 0 (x=441 -> 399..483) spills 24px into 5-tab slots
        # [363..423] & [459..519] (>150 px), so both PanelTabs(4) and PanelTabs(5) report active while OCR misses.
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        image[125:155, 399:483] = (255, 140, 40)
        main = HomeCook(Config('template'), device=ScreenshotDevice(image))
        assert PanelTabs(4).get(main) == 0
        assert PanelTabs(5).get(main) != 'unknown'
        assert main.cook_tab_layout() == (4, 0)


class TestSelect:
    def test_on_its_tab(self, clock):
        # 全部 shown, 玉米煎饼 on the card: the cell of 小份波波饼 is tapped, no tab
        device = SimCook(clock, tab=1)
        assert panel(device).panel_select('小份波波饼', tab=COOK_TAB_ALL, tabs=COOK_TABS)
        assert names(device) == ['RECIPE_小份波波饼']

    def test_selected(self, clock):
        device = SimCook(clock, tab=0)
        assert panel(device).panel_select('小份波波饼', tab=COOK_TAB_ALL, tabs=COOK_TABS)
        assert device.clicks == []

    def test_tab(self, clock):
        # 近期 shown, 全部 asked: the tab, then the recipe of 全部 is on the card
        device = SimCook(clock, tab=0)
        main = panel(device)
        PanelTabs(COOK_TABS).set(COOK_TAB_ALL, main=main)
        assert names(device) == ['PANEL_TAB_1']
        assert main.panel_select('玉米煎饼', tab=COOK_TAB_ALL, tabs=COOK_TABS)


class TestRecipesKnown:
    def test_read_once(self, clock, monkeypatch):
        device = SimRecipes(clock)
        main = panel(device)
        reads = []
        read = main._panel_read_cells
        monkeypatch.setattr(main, '_panel_read_cells', lambda grid=True: reads.append(device.offset) or read(grid=grid))
        monkeypatch.setattr(main, 'panel_selected', lambda name: device.card == name)
        main.panel_opened()
        names = ['火元素微粒', '光元素微粒', '绒绒云鞍具', '叶冠驼鞍具']
        assert main.panel_visible_recipes(names) == set(names)
        scan = len(reads)
        # Seen once: each is one tap away in any order, back up the list too, without reading it again
        for name in ('叶冠驼鞍具', '火元素微粒', '绒绒云鞍具', '光元素微粒'):
            assert main.panel_select(name)
            assert device.card == name
        assert len(device.clicks) == 4
        assert len(reads) == scan

    @pytest.mark.parametrize('name, grid, recipes', [
        # The first row is as high as the tabs of other panels: tapped where it is, no drag against the top of the list
        ('produce_furnace_bronze', False, ['木炭', '尘石砖', '风铜锭', '木炭']),
        ('produce_stove', True, ['暗元素微粒', '地元素微粒', '水元素微粒', '闪锡矿']),
    ])
    def test_first_row(self, clock, monkeypatch, name, grid, recipes):
        device = SimDevice(clock)
        image = frame(name)
        device.render = lambda: image
        device.screenshot()
        main = panel(device)
        monkeypatch.setattr(main, 'panel_selected',
                            lambda recipe: bool(device.clicks) and device.clicks[-1].name == f'RECIPE_{recipe}')
        main.panel_opened()
        for recipe in recipes:
            assert main.panel_select(recipe, grid=grid)
        assert device.drags == []
        assert len(device.clicks) == len(recipes)

    def test_sorted_anew(self, clock, monkeypatch):
        # What was known is wrong: it is read again, and a recipe that never opens is given up
        device = SimRecipes(clock)
        main = panel(device)
        monkeypatch.setattr(main, 'panel_selected', lambda name: device.card == name)
        main.panel_opened()
        assert main.panel_select('火元素微粒')
        device.dead = True
        assert not main.panel_select('光元素微粒')
        # where it was known, there again after a read that tells where the list is, and the taps of the search
        assert len(device.clicks) == 1 + 2 + PANEL_RECIPE_TAPS
        # Another building: nothing is known of it
        main.panel_opened()
        assert main._panel_known == [] and PANEL_RECIPES.offset == 0

    def test_known_from_the_visit_before(self, clock, monkeypatch):
        device = SimRecipes(clock)
        main = panel(device)
        reads = []
        read = main._panel_read_cells
        monkeypatch.setattr(main, '_panel_read_cells', lambda grid=True: reads.append(device.offset) or read(grid=grid))
        monkeypatch.setattr(main, 'panel_selected', lambda name: device.card == name)
        building = HomeBuilding.find('炼金台')
        names = {'火元素微粒', '光元素微粒', '绒绒云鞍具', '叶冠驼鞍具'}
        main.panel_opened(building)
        # One that is not in the list: read to its end
        assert main.panel_visible_recipes(names | {'雷雷云鞍具x'}) == names
        # The next visit reads nothing. What is not in the list is known too, for one who does not note it as locked
        device.offset, device.card = 0, ''
        device.screenshot()
        reads.clear()
        main.panel_opened(building)
        assert main.panel_visible_recipes(names) == names
        assert main.panel_visible_recipes(names | {'雷雷云鞍具x'}, today=True) == names
        assert main.panel_select('绒绒云鞍具') and main.panel_select('火元素微粒')
        assert reads == [] and len(device.clicks) == 2
        # The view is not where it was measured, by a row: one read puts it right
        PANEL_RECIPES.offset += 128
        assert main.panel_select('叶冠驼鞍具')
        assert len(reads) <= 1
        # Another building is another list
        main.panel_opened(HomeBuilding.find('工作台'))
        main.panel_tab(None, 1)
        assert main._panel_known == []

        # A level gained since then may have added it: looked for
        main.panel_opened(building)
        main.panel_visible_recipes(names | {'雷雷云鞍具x'})
        assert reads

    def test_list_grew(self, clock, monkeypatch):
        # Rows added over the ones known, and a name misread after that: every visit finds what it sees
        main = panel(SimDevice(clock))
        building = HomeBuilding.find('炼金台')

        def cells(names, top=270):
            return [(name, ClickButton((402, top + 100 * i - 70, 462, top + 100 * i - 20), name=f'RECIPE_{name}'),
                     432, top + 100 * i, 390, 474) for i, name in enumerate(names)]

        view = cells(['烈豹鞍具', '铁鬃霸主鞍具', '盖娅鞍具'])
        monkeypatch.setattr(main, '_panel_read_cells', lambda grid=True: view)
        main.panel_opened(building)
        main.panel_tab(None, 1)
        main._panel_recipe_cells()
        view = cells(['浮云鞍具', '烈豹鞍具', '铁景霸主鞍具', '盖娅鞍具'])
        main.panel_opened(building)
        main.panel_tab(None, 1)
        main._panel_recipe_cells()
        assert PANEL_RECIPES.offset == 0
        for _ in range(2):
            main.panel_opened(building)
            main.panel_tab(None, 1)
            for index, name in enumerate(['浮云鞍具', '烈豹鞍具', '铁鬃霸主鞍具', '盖娅鞍具']):
                cell = main._panel_known_cell(name)
                assert cell is not None and abs(cell.area[3] - (250 + 100 * index)) <= 2, name

    def test_offset_by_names(self, clock, monkeypatch):
        # The drags lost count: the names in view tell where the list is
        device = SimRecipes(clock)
        main = panel(device)
        main.panel_opened(HomeBuilding.find('炼金台'))
        main.panel_visible_recipes(['不在这里'])
        for lost in (None, 9999):
            PANEL_RECIPES.offset = lost
            main._panel_recipe_cells()
            assert abs(PANEL_RECIPES.offset - device.offset) <= 6


class TestQuantity:
    def test_min(self, clock):
        device = SimCard(clock, quantity=29)
        main = panel(device)
        assert main.panel_quantity_min()
        assert names(device) == ['PANEL_MIN']
        # already 1: nothing tapped
        device.clicks = []
        assert main.panel_quantity_min()
        assert device.clicks == []

    def test_card(self, clock):
        # the counters at the quantity 1: 1 element particle, 15 of the material
        device = SimCard(clock, quantity=29)
        stock, materials = panel(device).panel_card([15, 1])
        assert materials == [(1393, 1), (3436, 15)]

    def test_type(self, clock):
        device = SimCard(clock, quantity=1)
        assert panel(device).panel_set_quantity(29)
        assert device.texts == ['29']
        assert names(device) == ['PANEL_QUANTITY']

    def test_queue_row_duration_waiting(self):
        from datetime import timedelta
        from tasks.home.panel import QueueRowDuration

        ocr = QueueRowDuration((0, 0, 10, 10), name='OCR_ROW_TIME')
        assert ocr.format_result('等待中') == timedelta(0)
        assert ocr.format_result('02:19') == timedelta(minutes=2, seconds=19)

    def test_queue_row_duration_jp(self, monkeypatch):
        from datetime import timedelta
        from module.ocr import ocr as ocr_module
        from tasks.home.panel import QueueRowDuration

        warned = []
        monkeypatch.setattr(ocr_module.logger, 'warning', warned.append)
        ocr = QueueRowDuration((0, 0, 10, 10), name='OCR_ROW_TIME')
        # the hours of a JP row were dropped, 1時間34分 was 34 minutes
        assert ocr.format_result('1時間34分') == timedelta(hours=1, minutes=34)
        assert ocr.format_result('2日3時間') == timedelta(days=2, hours=3)
        assert ocr.format_result('1分0秒') == timedelta(minutes=1)
        assert ocr.format_result('開始待ち') == timedelta(0) and not warned


class TestIssue13CookBuildingLookup:
    def test_page_home_building_has_no_static_no5_cook_link(self):
        from tasks.base.page import page_home_building, page_home_cook

        assert page_home_cook not in page_home_building.links
        assert page_home_cook.links[page_home_building].name == 'MENU_CLOSE'

    def test_cook_open_skips_no5_feeding_trough_and_scrolls_to_pot(self, clock, tmp_path):
        import cv2
        from tasks.home.building import BuildingLayoutRecord, building_icon
        from tasks.home.keywords import HomeBuilding

        # Build Page 1 from `building_bubble_mid.webp` (which has NO 烹饪锅; has 孵化桩/风车磨坊/制革台/纺车)
        # and composite `13005 投食点` onto the middle tile (`NO.5` slot around (500, 465)) to reproduce
        # Issue #13 where `NO.5` on the user's homestead was `投食点` while `烹饪锅` was on Page 2.
        page1 = frame('building_bubble_mid').copy()
        trough = HomeBuilding.find(13005)
        tr_rgb, tr_mask = building_icon(trough).template(0.88)
        th, tw = tr_rgb.shape[:2]
        page1[460:460 + th, 495:495 + tw] = np.where(tr_mask > 0, tr_rgb, page1[460:460 + th, 495:495 + tw])
        # Page 2 (`building_top_bubble.webp`) has `烹饪锅` at (545, 515)
        page2 = frame('building_top_bubble')
        cook_panel = frame('cook_idle')

        class _SimIssue13(SimDevice):
            def __init__(self):
                self.mode = 'list_p1'
                super().__init__(clock)

            def render(self):
                if self.mode == 'cook':
                    return cook_panel
                if self.mode == 'list_p2':
                    return page2
                return page1

            def drag(self, p1, p2, *a, **kw):
                super().drag(p1, p2, *a, **kw)
                if self.mode == 'list_p1' and p2[1] < p1[1]:
                    self.mode = 'list_p2'
                elif self.mode == 'list_p2' and p2[1] > p1[1]:
                    self.mode = 'list_p1'

            def on_click(self, button):
                if button.name == 'BUILDING_10001' and self.mode == 'list_p2':
                    self.mode = 'cook'
                elif button.name == 'BUILDING_GOTO_COOK':
                    raise AssertionError('Must never click hardcoded NO.5 BUILDING_GOTO_COOK')

        dev = _SimIssue13()
        main = HomeCook(Config('template'), device=dev)
        main._building_layout = BuildingLayoutRecord.for_config('issue13', folder=str(tmp_path))
        # Ensure `13005 投食点` is genuinely visible on Page 1 while `10001 烹饪锅` is NOT on Page 1
        assert building_icon(trough).find(page1) is not None
        assert building_icon(HomeBuilding.find(10001)).find(page1) is None
        assert cv2 is not None

        assert main.cook_open() is True
        assert dev.mode == 'cook'
        assert 'BUILDING_10001' in names(dev)

    def test_cook_without_pot_or_kitchen_returns_zero_cleanly(self, clock, tmp_path, monkeypatch):
        from tasks.home import building as home_building
        from tasks.home.building import BuildingLayoutRecord

        page_no_pot = frame('building_bubble_mid')

        class _SimNoPot(SimDevice):
            def render(self):
                return page_no_pot

        dev = _SimNoPot(clock)
        main = HomeCook(Config('template'), device=dev)
        main._building_layout = BuildingLayoutRecord.for_config('nopot', folder=str(tmp_path))
        monkeypatch.setattr(home_building.OCR_BUILDING_LIST, 'detect_and_ocr', lambda img: [])

        assert main.cook() == 0


class TestQualityPreference:
    @pytest.mark.parametrize('name, lang', [
        ('cook_idle', 'cn'), ('cook_tab_all', 'cn'), ('mill_card_corn', 'cn'), ('jp_cook_grid', 'jp')])
    def test_switch_is_tapped(self, clock, monkeypatch, name, lang):
        set_game_lang(lang)
        try:
            device = SimQuality(clock, name)
            main = panel(device)
            read = main.panel_quality_high
            assert read() is False
            # the frames are of the low preference: the text of the other one after a tap on the words
            monkeypatch.setattr(main, 'panel_quality_high', lambda: True if device.high else read())
            assert main.panel_quality_preference(True) is True
            assert names(device) == ['PANEL_QUALITY_LABEL']
        finally:
            set_game_lang('cn')

    def test_already_set(self, clock):
        device = SimQuality(clock)
        assert panel(device).panel_quality_preference(False) is True
        assert device.clicks == []

    def test_switch_without_effect(self, clock):
        device = SimQuality(clock, switch=False)
        assert panel(device).panel_quality_preference(True) is False
        # card after card without effect must not add up to GameTooManyClickError
        assert names(device) == ['PANEL_QUALITY_LABEL'] * 2

    def test_card_without_preference(self, clock):
        # a product of one quality has no switch
        device = SimQuality(clock, 'produce_stove')
        assert panel(device).panel_quality_high() is None
        assert panel(device).panel_quality_preference(True) is False
        assert device.clicks == []
