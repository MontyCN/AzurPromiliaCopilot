"""Unit tests for automatic homestead mount saddle crafting."""
from module.config.config_file import ConfigFile
from tasks.home.keywords import HomeBuilding, HomeProduct, HomeSaddleRecipe
from tasks.home.panel import ProductionPanel
from tasks.home.produce import HomeProduce
from tasks.home.saddle import (
    WORKBENCH_ID,
    WORKSHOP_ID,
    SaddleRecord,
    is_flying_saddle,
    is_water_saddle,
    saddle_buildings_needed,
    saddle_candidates_for_building,
    saddle_priority_key,
)


def test_saddle_recipe_keywords_loaded_and_classified():
    assert len(HomeSaddleRecipe.instances) >= 40
    # 森彩灵蝶鞍具 (moveType='6', 工作台+工作室)
    butterfly = HomeSaddleRecipe.find(600024)
    assert butterfly.cn == '森彩灵蝶鞍具'
    assert is_flying_saddle(butterfly) is True
    assert 1 in butterfly.group and 20 in butterfly.group

    # 星鳐鞍具 (moveType='2|3', fly + swim)
    ray = HomeSaddleRecipe.find(600018)
    assert is_flying_saddle(ray) is True
    assert is_water_saddle(ray) is True

    # 音霸蛙鞍具 (moveType='1|3', ground + swim)
    frog = HomeSaddleRecipe.find(600029)
    assert is_flying_saddle(frog) is False
    assert is_water_saddle(frog) is True

    # 拉加野猪鞍具 (moveType='1', ground only)
    boar = HomeSaddleRecipe.find(600000)
    assert is_flying_saddle(boar) is False
    assert is_water_saddle(boar) is False


def test_saddle_priority_prefers_owned_flying_then_unowned_flying_then_owned_water_and_ground():
    owned_kibos = {500185, 500370, 500025}  # 森彩灵蝶, 音霸蛙, 拉加野猪
    butterfly = HomeSaddleRecipe.find(600024)  # owned flying
    dragon = HomeSaddleRecipe.find(600008)     # unowned flying (碧羽灵龙)
    frog = HomeSaddleRecipe.find(600029)       # owned water (音霸蛙)
    boar = HomeSaddleRecipe.find(600000)       # owned ground (拉加野猪)
    sheep = HomeSaddleRecipe.find(600001)      # unowned ground (炎灼角羊)

    ranked = sorted([sheep, boar, frog, dragon, butterfly], key=lambda r: saddle_priority_key(r, owned_kibos))
    assert [r.id for r in ranked] == [butterfly.id, dragon.id, frog.id, boar.id, sheep.id]


def test_saddle_record_persistence_and_home_level_unlock(tmp_path):
    rec = SaddleRecord(ConfigFile('apc', 'saddles', folder=str(tmp_path)))
    rec.mark_owned(500185, now=1000)
    rec.mark_locked(600008, home_level=20, now=1000)
    rec.save()

    reloaded = SaddleRecord(ConfigFile('apc', 'saddles', folder=str(tmp_path)))
    assert reloaded.is_owned(500185) is True
    assert 600008 in reloaded.locked_recipes(home_level=20, now=2000)
    # Leveling up immediately clears stale locked recipes for re-checking
    assert 600008 not in reloaded.locked_recipes(home_level=25, now=2000)
    # TTL expiry also clears locked recipes
    assert 600008 not in reloaded.locked_recipes(home_level=20, now=1000 + 13 * 3600)


def test_a_saddle_short_of_materials_waits_for_them(tmp_path):
    record = SaddleRecord(ConfigFile('saddles_short', 'saddles', folder=str(tmp_path)))
    copper, horn = ('common_item', 300001), ('common_item', 999)
    plank = HomeProduct.find(302001).output[:2]
    record.mark_short(600001, [(plank, 4)], now=1000)
    record.mark_short(600002, [(plank, 4), (horn, 2)], now=1000)
    # The counter fits no material of the recipe: nothing to wait for but the time
    record.mark_short(600003, [(None, 2)], now=1000)
    record.save()
    record = SaddleRecord(ConfigFile('saddles_short', 'saddles', folder=str(tmp_path)))

    def waiting(stock, now=2000, reserves=None):
        return record.waiting(HomeProduce.saddle_stock(stock, reserves, reserve=100), now=now)

    assert waiting({}) == {600001, 600002, 600003}
    assert waiting({plank: 3, copper: 5000}) == {600001, 600002, 600003}
    # What it lacked is there, the horn of the other one is still not known
    assert waiting({plank: 4}) == {600002, 600003}
    # An order needs the plank first
    assert waiting({plank: 6}, reserves={plank: 5}) == {600001, 600002, 600003}
    assert waiting({plank: 9}, reserves=lambda: {plank: 5}) == {600002, 600003}
    # In any case after 8 h
    assert waiting({}, now=1000 + 8 * 3600) == set()

    bench = HomeBuilding.find(1000)
    every = saddle_candidates_for_building(bench, record, home_level=65)
    assert len(every) > 1
    left = saddle_candidates_for_building(bench, record, home_level=65, waiting={every[0].id})
    assert left == every[1:]


def test_saddle_buildings_needed_respects_workbench_and_workshop(tmp_path):
    rec = SaddleRecord(ConfigFile('apc', 'saddles', folder=str(tmp_path)))
    wb = HomeBuilding.find(WORKBENCH_ID)
    ws = HomeBuilding.find(WORKSHOP_ID)
    assert len(saddle_candidates_for_building(wb, rec)) > 20
    assert len(saddle_candidates_for_building(ws, rec)) > len(saddle_candidates_for_building(wb, rec))

    # Without 工作室 placed: picks 工作台 only (never wastes scroll searching unbuilt Lv30 workshop)
    assert [b.id for b in saddle_buildings_needed(rec, workshop_present=False)] == [WORKBENCH_ID]
    # With 工作室 placed: picks 工作室 (covers all 45 saddles)
    assert [b.id for b in saddle_buildings_needed(rec, workshop_present=True)] == [WORKSHOP_ID]

    # Once every 工作台 saddle is owned, 工作台 is no longer visited
    for r in HomeSaddleRecipe.instances.values():
        if 1 in r.group:
            rec.mark_owned(r.saddle)
    assert saddle_buildings_needed(rec, workshop_present=False) == []
    # 工作室 still has Lv30+ saddles pending
    assert [b.id for b in saddle_buildings_needed(rec, workshop_present=True)] == [WORKSHOP_ID]


def test_panel_match_recipe_cell_handles_glued_and_single_char_ocr_typos():
    from module.base.button import ClickButton

    panel = object.__new__(ProductionPanel)
    cells = [
        ('碧羽灵龙鞍具风剪鹰鞍具', ClickButton((480, 449, 640, 499), name='R1'), 560, 519, 480, 640),
        ('铁景霸主鞍具', ClickButton((700, 325, 760, 375), name='R2'), 730, 395, 700, 760),
    ]
    b1 = panel._match_recipe_cell('碧羽灵龙鞍具', cells, grid=True)
    b2 = panel._match_recipe_cell('风剪鹰鞍具', cells, grid=True)
    b3 = panel._match_recipe_cell('铁鬃霸主鞍具', cells, grid=True)
    assert b1 is not None and b2 is not None and b3 is not None
    # Left half for 碧羽灵龙鞍具, right half for 风剪鹰鞍具
    assert b1.area[0] < b2.area[0]


def _cell(text, y1, x=428):
    from module.base.button import ClickButton
    return text, ClickButton((x - 30, y1 - 70, x + 30, y1 - 20), name='R'), x, y1, x - 45, x + 45


def test_a_saddle_one_glyph_apart_is_another_saddle():
    panel = object.__new__(ProductionPanel)
    # the end of the list on 12-22: 火岩卫鞍具 owned, 水岩卫鞍具 at the top of the list out of view
    cells = [_cell('火岩卫鞍具', 620), _cell('铁景霸主鞍具', 400, 730)]
    for tap in (True, False):
        assert panel._match_recipe_cell('水岩卫鞍具', cells, tap=tap) is None
        assert panel._match_recipe_cell('火岩卫鞍具', cells, tap=tap) is not None
    # a glyph that makes no other name is still a misread
    assert panel._match_recipe_cell('铁鬃霸主鞍具', cells) is not None


def test_no_tap_on_the_tabs_for_a_row_half_out_of_view():
    from tasks.home.panel import PANEL_CELL_TOP, PANEL_TAB_Y
    panel = object.__new__(ProductionPanel)
    # its picture is under the tabs: seen, not tapped
    cells = [_cell('烈豹鞍具', 191, 636)]
    assert panel._match_recipe_cell('烈豹鞍具', cells) is None
    assert panel._match_recipe_cell('烈豹鞍具', cells, tap=False) is not None
    # the lower half of the picture shows
    cell = panel._match_recipe_cell('烈豹鞍具', [_cell('烈豹鞍具', 228, 636)])
    assert cell.area == (606, PANEL_CELL_TOP, 666, 208) and PANEL_CELL_TOP > PANEL_TAB_Y[1]
    # a whole row is tapped as before
    assert panel._match_recipe_cell('烈豹鞍具', [_cell('烈豹鞍具', 276, 636)]).area == (606, 206, 666, 256)


def test_panel_start_does_not_return_true_before_click_when_old_finished_row_exists():
    from types import SimpleNamespace

    p = object.__new__(ProductionPanel)
    clicks = []
    idle_seq = [2, 2, 1]
    p.panel_idle_rows = lambda: idle_seq[0]
    p.panel_finished_rows = lambda: ['OLD_BASKET']
    p.ui_additional = lambda: False

    def _appear_click(asset, interval=3):
        clicks.append(asset)
        idle_seq.pop(0)
        return True

    p.appear_then_click = _appear_click

    def _loop(skip_first=False, timeout=10):
        for i in range(4):
            yield i

    p.loop = _loop
    p.device = SimpleNamespace(image=None)
    assert p.panel_start() is True
    assert len(clicks) >= 1


def test_panel_start_confirms_via_material_drop_on_large_queue_building():
    from types import SimpleNamespace
    import numpy as np

    p = object.__new__(ProductionPanel)
    clicks = []
    # High-level (Lv.46) building has 6 queue slots: 4 visible 空闲中 rows stay at 4 after batch 1 starts!
    p.panel_idle_rows = lambda: 4
    p.panel_finished_rows = lambda: []
    p.ui_additional = lambda: False
    p.device = SimpleNamespace(image=np.zeros((720, 1280, 3), dtype=np.uint8))

    mat_reads = iter([[(1320, 400)], [(920, 400)]])
    p.panel_materials = lambda needs=(): next(mat_reads)

    def _appear_click(asset, interval=3):
        clicks.append(asset)
        return True

    p.appear_then_click = _appear_click
    p.loop = lambda skip_first=False, timeout=10: iter(range(4))

    assert p.panel_start() is True
    # Must stop immediately after 1 click when owned wheat dropped 1320 -> 920 (no double/triple queueing!)
    assert len(clicks) == 1
