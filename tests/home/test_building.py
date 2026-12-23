import numpy as np
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from assets.home.produce.asset import BUILDING_COLLECT
from module.config.config import Config
from tasks.base.page import page_home, page_home_building, page_home_cook, page_home_produce, page_main
from tasks.home.building import (
    BUILDING_LIST, BUILDING_LIST_DRAG, BuildingLayoutRecord, OCR_BUILDING_LIST, building_icon, building_slots_from_ocr,
)
from tasks.home.home import Home
from tasks.home.keywords import HomeBuilding
from tests.sim import SimDevice


def center(button):
    x1, y1, x2, y2 = button.area
    return (x1 + x2) // 2, (y1 + y2) // 2


class LongList(SimDevice):
    """
    建筑管理 with eleven rows of tiles, put together from frames: the list as long as the one of an old homestead.
    Its rows, 256 px apart: frame, y of its first row, rows taken
    """
    ROWS = [('building_collected', 147, 2), ('hatch_building_idle', 114, 2), ('building_forge_1221', 125, 2),
            ('hatch_building_idle', 114, 2), ('building_mine_idle', 179, 2)]
    offset = 0

    def __init__(self, clock=None):
        self.frame = image_load('collection/home/building_collected.webp')
        x1, y1, x2, y2 = BUILDING_LIST
        rows = [self.frame[y1:147 - 22, x1:x2]]
        for file, y, count in self.ROWS:
            image = image_load(f'collection/home/{file}.webp')
            for row in range(count):
                top = y - 22 + 256 * row
                rows.append(image[top:top + 256, x1:x2])
        rows.append(np.repeat(rows[0][:1], 80, axis=0))
        self.content = np.concatenate(rows)
        super().__init__(clock)

    def render(self):
        x1, y1, x2, y2 = BUILDING_LIST
        image = self.frame.copy()
        image[y1:y2, x1:x2] = self.content[self.offset:self.offset + y2 - y1]
        return image

    def on_drag(self, p1, p2):
        end = len(self.content) - (BUILDING_LIST[3] - BUILDING_LIST[1])
        self.offset = min(max(self.offset + p1[1] - p2[1], 0), end)


class TestGoto:
    def test_there_and_back(self, clock, tmp_path):
        device = LongList(clock)
        main = Home(Config('template'), device=device)
        layout = main._building_layout = BuildingLayoutRecord.for_config('goto_test', folder=str(tmp_path))
        # Frames of several homesteads: rows 1, 2 and 9, 10 of the list are at their NO.x
        names = {5: '烹饪锅', 6: '风铜矿场'}
        layout.update_slots({no: HomeBuilding.find(name).id for no, name in names.items()})
        BUILDING_LIST_DRAG.offset = 0
        x, y = center(main.building_goto(HomeBuilding.find('烹饪锅')))
        assert abs(x - 545) < 15 and abs(y - 515) < 15
        assert not device.drags
        # From far down in the list straight back
        device.offset = BUILDING_LIST_DRAG.offset = 1400
        main.device.screenshot()
        assert main.building_goto(HomeBuilding.find('烹饪锅')) is not None
        assert BUILDING_LIST_DRAG.offset - device.offset in range(-4, 5)
        assert len(device.drags) <= 4

    def test_wrong_place(self, clock, tmp_path):
        device = LongList(clock)
        main = Home(Config('template'), device=device)
        layout = main._building_layout = BuildingLayoutRecord.for_config('goto_test', folder=str(tmp_path))
        cook, copper = HomeBuilding.find('烹饪锅'), HomeBuilding.find('风铜矿场')
        layout.update_slots({5: cook.id})
        # The offset is a row off: NO.x of the label puts it right
        BUILDING_LIST_DRAG.offset = -256
        x, y = center(main.building_goto(cook))
        assert abs(y - 515 + device.offset) < 15 and abs(BUILDING_LIST_DRAG.offset - device.offset) < 4
        # The homestead was rebuilt: another building stands there, it is not opened and its place is learned
        layout.slots = {5: copper.id}
        assert main.building_goto(copper) is None
        assert layout.slots == {5: cook.id}
        assert main.building_goto(HomeBuilding.find('孵化桩')) is None

    def test_end_of_list(self, clock, tmp_path):
        # Measured two rows short (live 2026-12-23): the list is at its end and goes no further, 20 drags against it
        device = LongList(clock)
        main = Home(Config('template'), device=device)
        layout = main._building_layout = BuildingLayoutRecord.for_config('goto_test', folder=str(tmp_path))
        device.on_drag((0, 9999), (0, 0))
        main.device.screenshot()
        results = OCR_BUILDING_LIST.detect_and_ocr(main.device.image)
        slots, _ = building_slots_from_ocr(results)
        slot, building = max(slots.items())
        layout.update_slots({slot: building.id})
        row = (slot - 1) // 3
        BUILDING_LIST_DRAG.offset = 147 + 256 * row - 900
        assert main.building_goto(building) is not None
        assert len(device.drags) <= 2
        # The same place not known at all: read, no way back to the start
        device.drags.clear()
        BUILDING_LIST_DRAG.offset = None
        assert main.building_goto(building) is not None
        assert len(device.drags) <= 1

    def test_bubble(self, clock, tmp_path):
        # A bubble hides NO.x and name of the tile: its neighbours tell where it is
        frame = image_load('collection/home/building_top_bubble.webp')
        device = SimDevice(clock)
        device.render = lambda: frame
        device.screenshot()
        main = Home(Config('template'), device=device)
        main._building_layout = BuildingLayoutRecord.for_config('goto_test', folder=str(tmp_path))
        bench = HomeBuilding.find('工作台')
        main._building_layout.update_slots({1: bench.id})
        BUILDING_LIST_DRAG.offset = 0
        x, y = center(main.building_goto(bench))
        assert abs(x - 255) < 15 and abs(y - 260) < 15
        assert main._building_layout.slots == {1: bench.id}

    def test_open(self, clock, monkeypatch):
        # A panel closes to the list where it was, the hub opens it at its top
        main = Home(Config('template'), device=LongList(clock))
        monkeypatch.setattr(main, 'ui_goto', lambda page: None)
        for page, offset in ((page_home_produce, 700), (page_home_cook, 700), (page_home_building, 700), (page_home, 0),
                             (page_main, 0)):
            BUILDING_LIST_DRAG.offset = 700
            monkeypatch.setattr(main, 'ui_get_current_page', lambda page=page: page)
            main.building_list_open()
            assert BUILDING_LIST_DRAG.offset == offset, page


class TestBuildingList:
    @image('home/building.webp')
    def test_find(self, main: Home):
        # NO.5 烹饪锅, the tile under its name, where BUILDING_GOTO_COOK clicks (450, 470, 640, 560)
        x, y = center(main.building_find(HomeBuilding.find('烹饪锅')))
        assert abs(x - 545) < 15 and abs(y - 515) < 15
        x, y = center(main.building_find(HomeBuilding.find('工作台')))
        assert abs(x - 255) < 15 and abs(y - 260) < 15

    @image('home/building.webp')
    def test_collect_shows(self, main: Home):
        # 一键收取 above the chest: goods are ready in some building
        assert main.appear(BUILDING_COLLECT)

    @image('home/building_particle_cap.webp')
    def test_collect_particle_cap(self, main: Home):
        # 上限已满 after 一键收取 of the building list (issue #54, the reporter's frame on 生产订单材料):
        # the homestead popups confirm it, so building_collect goes on instead of waiting until GameStuckError
        assert not main.appear(BUILDING_COLLECT)
        assert main.handle_home_popup()
        assert [c.name for c in main.device.clicks] == ['POPUP_CONFIRM']

    @image('home/building_collected.webp')
    def test_collected(self, main: Home):
        # nothing to take, every name shows
        assert not main.appear(BUILDING_COLLECT)
        x, y = center(main.building_find(HomeBuilding.find('风铜矿场')))
        assert 800 < x < 880 and 480 < y < 560

    @image('home/building_top_bubble.webp')
    def test_bubbled_anchor_resolution(self, main: Home, tmp_path):
        # On building_top_bubble.webp, NO.1 工作台 (shared pixel sprite) is bubbled so cropped label OCR
        # cannot confirm it; anchor NO.4 + BuildingLayoutRecord resolves NO.1 cleanly, while NO.3 林果园
        # matches directly via its unique pixel sprite!
        layout = BuildingLayoutRecord.for_config('bld_test', folder=str(tmp_path))
        workbench = HomeBuilding.find('工作台')
        orchard = HomeBuilding.find('林果园')
        layout.update_slots({1: workbench.id, 3: orchard.id}, now=1000)
        found, anchors = main.building_view_scan(targets=[workbench, orchard], layout=layout)
        assert [b.id for b, _, _ in found] == [workbench.id, orchard.id]
        by_id = {b.id: t for b, t, _ in found}
        cx1, cy1 = center(by_id[workbench.id])
        cx3, cy3 = center(by_id[orchard.id])
        assert 190 < cx1 < 310 and 200 < cy1 < 310
        assert 770 < cx3 < 900 and 200 < cy3 < 310
        assert any(num == 4 for num, _ in anchors)

        # Layout persistence & known_absent check
        layout.mark_scanned({1: workbench.id, 3: orchard.id}, max_seen=6, now=1000)
        layout.save()
        reloaded = BuildingLayoutRecord.for_config('bld_test', folder=str(tmp_path))
        assert reloaded.slots_of(workbench.id) == [1]
        assert reloaded.known_absent(2022, now=1200)
        assert not reloaded.known_absent(2022, now=1200 + 7 * 3600)

    @image('home/building_top_bubble.webp')
    def test_pixel_sprites_top_bubble(self, main: Home, monkeypatch):
        # NO.1 工作台, NO.2 星辉矿场, NO.3 林果园, NO.6 风铜矿场 are all bubbled (names hidden).
        # Unique pixel sprites locate 共鸣石台, 烹饪锅 (and even bubbled 林果园) with zero OCR!
        from tasks.home import building as home_building

        def no_ocr(*args, **kwargs):
            raise AssertionError('OCR should not run')

        monkeypatch.setattr(home_building.OCR_BUILDING_LIST, 'detect_and_ocr', no_ocr)
        bench = HomeBuilding.find('共鸣石台')
        pot = HomeBuilding.find('烹饪锅')
        found, anchors = main.building_view_scan(targets=[bench, pot])
        assert anchors == []
        assert [b.id for b, _, _ in found] == [bench.id, pot.id]
        cx, cy = center(found[0][1])
        assert 190 < cx < 310 and 470 < cy < 560
        # Bubbled 林果园 (no OCR, no cache!) still matches directly via BuildingIcon
        orchard_btn = building_icon(HomeBuilding.find('林果园')).find(main.device.image)
        assert orchard_btn is not None and 770 < center(orchard_btn)[0] < 900 and 200 < center(orchard_btn)[1] < 310

    @image('home/building_bubble_mid.webp')
    def test_pixel_sprites_mid_bubble(self, main: Home, monkeypatch):
        from tasks.home import building as home_building

        def no_ocr(*args, **kwargs):
            raise AssertionError('OCR should not run')

        monkeypatch.setattr(home_building.OCR_BUILDING_LIST, 'detect_and_ocr', no_ocr)
        wanted = [HomeBuilding.find(i) for i in (9001, 3023, 2007, 2008)]
        found, _ = main.building_view_scan(targets=wanted)
        assert {b.id for b, _, _ in found} == {9001, 3023, 2007, 2008}
        assert building_icon(HomeBuilding.find('共鸣石台')).find(main.device.image) is None

    @image('home/building_after_collect.webp')
    def test_pixel_sprites_after_collect(self, main: Home):
        bench = main.building_find(HomeBuilding.find('共鸣石台'))
        assert bench is not None and 190 < center(bench)[0] < 310 and 470 < center(bench)[1] < 560
        workbench = main.building_find(HomeBuilding.find('工作台'))
        assert workbench is not None and 190 < center(workbench)[0] < 310 and 210 < center(workbench)[1] < 310

    def test_sprite_only_sweep_does_not_poison_known_absent(self, tmp_path):
        from module.config.config_file import ConfigFile
        from tasks.home.building import BuildingLayoutRecord
        file = ConfigFile('apc', 'buildings', folder=str(tmp_path))
        rec = BuildingLayoutRecord(file)
        # Sprite-only sweep leaves slots empty, marks only unfound targets absent
        rec.mark_scanned({}, max_seen=0, now=1000)
        rec.mark_absent([2015], now=1000)
        rec.save()
        reloaded = BuildingLayoutRecord(file)
        assert reloaded.known_absent(2015, now=1060) is True
        assert reloaded.known_absent(11001, now=1060) is False
        assert reloaded.known_absent(2004, now=1060) is False
        # Later seeing 2015 via sprite clears absence
        reloaded.mark_present(2015)
        assert reloaded.known_absent(2015, now=1060) is False
        # Invalidate clears absent too
        reloaded.mark_absent([2015], now=1000)
        reloaded.invalidate()
        assert reloaded.known_absent(2015, now=1060) is False

    def test_building_inventory_counts_multi_copy_instances(self, tmp_path, monkeypatch):
        from collections import Counter
        from types import SimpleNamespace
        from tasks.home import building as home_building
        from tasks.home.building import BuildingLayoutRecord, HomeBuildingList, building_slots_from_ocr

        def box(text, x, y):
            return SimpleNamespace(ocr_text=text, box=(x, y, x + 60, y + 24))

        # Viewport 1: NO.1 工作台, NO.5 烹饪锅, NO.7 熔炉, plus NO.8 孵化桩 with missing NO.8 label (inferred from NO.7)
        frame1 = [
            box('NO.1', 171, 147), box('工作台', 172, 173),
            box('NO.2', 461, 147), box('孵化桩', 462, 173),
            box('NO.3', 750, 147), box('纺车', 750, 173),
            box('NO.4', 171, 403), box('熔炉', 171, 428),
            box('NO.5', 460, 403), box('烹饪锅', 460, 428),
            # NO.6 label missing/clipped, inferred from NO.4/NO.5 grid
            box('孵化桩', 750, 428),
        ]
        # Overlapping Viewport 2: re-sees NO.4 熔炉 & NO.5 烹饪锅 + new NO.7 熔炉, NO.8 孵化桩, NO.9 纺车, NO.10 烹饪锅
        frame2 = [
            box('NO.4', 171, 147), box('熔炉', 171, 173),
            box('NO.5', 460, 147), box('烹饪锅', 460, 173),
            box('NO.6', 750, 147), box('孵化桩', 750, 173),
            box('NO.7', 171, 403), box('熔炉', 171, 428),
            box('NO.8', 460, 403), box('孵化桩', 460, 428),
            box('NO.9', 750, 403), box('纺车', 750, 428),
            box('NO.10', 171, 658), box('烹饪锅', 171, 683),
        ]

        slotted1, unslotted1 = building_slots_from_ocr(frame1)
        assert unslotted1 == []
        assert slotted1[6].cn == '孵化桩'

        frames = [frame1, frame2]
        idx = {'i': 0}

        def fake_insight(main_obj, find):
            for i in range(len(frames)):
                idx['i'] = i
                find()
            return None

        monkeypatch.setattr(home_building.BUILDING_LIST_DRAG, 'insight', fake_insight)
        monkeypatch.setattr(home_building.OCR_BUILDING_LIST, 'detect_and_ocr', lambda img: frames[idx['i']])

        bld = HomeBuildingList.__new__(HomeBuildingList)
        bld.config = SimpleNamespace(is_template_config=True)
        bld.device = SimpleNamespace(image=None)
        bld._building_layout = BuildingLayoutRecord.for_config('inv_test', folder=str(tmp_path))
        bld.building_list_enter = lambda: None
        bld.building_collect = lambda: False

        inv = bld.building_inventory()
        counts = Counter(b.cn for b in inv)
        assert counts == {'工作台': 1, '孵化桩': 3, '纺车': 2, '熔炉': 2, '烹饪锅': 2}

        # 12-22 04:08: the scan ended before the end of the list, the second one reads on
        ends = iter([[frame1], [frame1, frame2]])

        def scans(main_obj, find):
            for frames[:] in [next(ends)]:
                fake_insight(main_obj, find)

        monkeypatch.setattr(home_building.BUILDING_LIST_DRAG, 'insight', scans)
        inv = bld.building_inventory()
        assert len(inv) == 10

        # both ended early, at different places: nothing known is dropped
        ends = iter([[frame1], [frame1, frame2[:8]]])
        bld._building_layout.update_slots({12: 13013})
        inv = bld.building_inventory()
        assert '空铁矿场' in [b.cn for b in inv] and len(inv) == 11
        assert bld._building_layout.slots_of(13013) == [12]

        # read to the same end twice: the building after it was taken down
        ends = iter([[frame1, frame2], [frame1, frame2]])
        inv = bld.building_inventory()
        assert len(inv) == 10
        assert bld._building_layout.slots_of(13013) == []

        # 12-23 04:14: read to its end, five names on the way not: a look at their rows, not at the whole list again
        cut = [r for r in frame2 if r.ocr_text not in ('NO.8', '孵化桩', 'NO.9')]
        ends = iter([[frame1[:6], cut]])
        rows = []

        def row(slot):
            rows.append(slot)
            frames[:] = [frame2]
            idx['i'] = 0
            return True

        bld.building_row = row
        inv = bld.building_inventory()
        assert Counter(b.cn for b in inv) == counts
        # NO.9 is told by its place beside NO.7
        assert rows == [8]


class TestForge1221:
    # live 2026-12-21: the 锻造铺 sprite scores 0.62 (threshold 0.65) since the 12-17 update, its name reads fine
    @image('home/building_forge_1221.webp')
    def test_forge_by_name(self, main: Home):
        from tasks.home.keywords import HomeBuilding
        forge = HomeBuilding.find(2024)
        assert main.building_match_sprite(forge) is None
        found, _ = main.building_view_scan(targets=[forge], ocr_fallback=True)
        assert [(b.cn, slot) for b, _, slot in found] == [('锻造铺', 15)]
