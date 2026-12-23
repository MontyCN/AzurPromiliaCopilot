import os
from types import SimpleNamespace

import numpy as np
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from module.base.button import ClickButton, get_button
from module.config.config import Config
from module.ocr.ocr import Digit, Ocr
from tasks.grow.keywords import ExpItem, TalentRune
from tasks.item.icon import ItemIcon, SCALE_BAG
from tasks.item.keywords import Item
from tasks.planner import planner as planner_task
from tasks.planner.model import AVATAR, UNI, CharacterState, Plan, StarState, Targets
from tasks.planner.planner import PARTIAL_RETRY, Planner
from tasks.planner.scan import (
    OCR_CHAR_NAME, find_roster_ys, parse_gear_title, parse_star_state, star_key)
from tasks.planner import scan as planner_scan
from tasks.planner import stock as planner_stock
from tasks.planner.stock import (
    BAG_GRID, BAG_LIST, BAG_SUB_TAB, OCR_BAG_DETAIL_TITLE, OCR_BAG_UNI, count_area, is_cell_selected,
    parse_uni, resolve_rune_box)
from tests.sim import SimDevice

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestCharacterName:
    @image('grow/character_member.webp')
    def test_member(self, main: Planner):
        assert main.character_name() == '末音'
        assert OCR_CHAR_NAME.ocr_single_line(main.device.image).id == 109001
        assert OCR_CHAR_NAME.has_text is True

    @image('grow/character_avatar.webp')
    def test_avatar(self, main: Planner):
        # The player's name there is masked in the frame; no character of the game data is the avatar
        assert main.character_name() == AVATAR
        assert OCR_CHAR_NAME.has_text is False

    @image('planner/character_no_kibo.webp')
    def test_no_kibo_member(self, main: Planner):
        assert main.character_name() == '卡塔露'
        assert main.character_kibo_level() == 0
        assert find_roster_ys(main.device.image) == [178, 258, 338, 418, 498, 578]

    def test_no_kit_for_unknown_text(self):
        assert OCR_CHAR_NAME.format_result('一个玩家的名字') is None
        assert OCR_CHAR_NAME.has_text is True
        assert OCR_CHAR_NAME.format_result('') is None
        assert OCR_CHAR_NAME.has_text is False
        assert OCR_CHAR_NAME.format_result('涂山小玉').cn == '涂山小玉'
        # 芃芃 in the name font, 12-18 live
        assert OCR_CHAR_NAME.format_result('梵凡').cn == '芃芃'
        assert OCR_CHAR_NAME.format_result('梵芃').cn == '芃芃'


class TestStarAndGear:
    @image('grow/star_tab.webp')
    def test_star(self, main: Planner):
        rank, runes = main.star_read()
        # The avatar at 临阶度 III: four runes can be given, 铁鬃统御·烁 not
        assert rank == 3
        assert [name for _, name in runes] == ['狼神之影·烁', '花之冠冕·烁', '披荆斩棘·烁', '铁鬃统御·烁',
                                               '花之冠冕·烁']
        assert parse_star_state(rank, runes) == StarState(rank=3, slotted=(False,) * 5)

    @image('planner/star_tab_partial.webp')
    def test_star_partial(self, main: Planner):
        rank, runes = main.star_read()
        assert rank == 4
        # Screen slot 4 (雾月之心·辉 可赐予) maps to table index 3
        assert parse_star_state(rank, runes) == StarState(rank=4, slotted=(True, True, True, False, True))

    @image('planner/star_tab_full.webp')
    def test_star_full(self, main: Planner):
        rank, runes = main.star_read()
        assert rank == 5
        assert all(TalentRune.find_ocr(name) is not None for _, name in runes)
        assert parse_star_state(rank, runes) == StarState(rank=5, slotted=(True, True, True, True, True))

    def test_star_rank_by_its_shape(self):
        # Live 12-23: OCR read II as I two times out of three
        main = Planner(Config('template'), device=SimDevice())
        for name, rank in (('grow/star_rank_ready', 1), ('grow/star_rank_reward', 2), ('grow/star_tab', 3),
                           ('planner/star_tab_partial', 4), ('planner/jp_star_char2', 4), ('planner/star_tab_full', 5)):
            main.device.image = image_load(os.path.join(ROOT, 'collection', f'{name}.webp'))
            assert main.star_rank_read() == rank, name
            # No numeral to see
            main.device.image[60:125, 860:960] = 90
            assert main.star_rank_read() == 0
        # The ranks shown by the arrow beside it, 12-23: each template is taken for itself only
        for rank, asset in enumerate(planner_scan.STAR_RANKS_WHITE, start=1):
            main.device.image = np.full((720, 1280, 3), 60, np.uint8)
            x1, y1, x2, y2 = get_button(asset).area
            main.device.image[y1:y2, x1:x2] = image_load(
                os.path.join(ROOT, 'assets', 'grow', 'gear', f'STAR_RANK_{rank}.webp'))
            assert main.star_rank_read() == rank

    def test_star_reads_each_name_once(self, monkeypatch):
        main = Planner(Config('template'), device=SimDevice())
        reads = []
        read = Ocr.ocr_single_line
        monkeypatch.setattr(Ocr, 'ocr_single_line', lambda self, image: reads.append(self.name) or read(self, image))
        for name in ('grow/star_rank_ready', 'grow/star_rank_reward'):
            main.device.image = image_load(os.path.join(ROOT, 'collection', f'{name}.webp'))
            reads.clear()
            first = main.star_read()
            # The runes of I are gone on the tab of II: other icons, read again (花之冠冕·烁 may stay)
            assert 3 <= reads.count('StarRuneName') <= 5 and len(reads) == reads.count('StarRuneName')
            count = len(reads)
            assert main.star_read() == first and len(reads) == count

    @image('grow/gear_replace.webp')
    def test_gear_title(self, main: Planner):
        assert main.replace_tab_read() == '手饰'
        assert main.gear_title_read() == ('卓行先锋之戒', 0)
        assert main.gear_quality_read().cn == '进阶'
        assert main.replace_is_equipped() is True

    @image('planner/gear_replace_armor.webp')
    def test_gear_title_armor(self, main: Planner):
        assert main.replace_tab_read() == '上装'
        assert main.gear_title_read() == ('游历者之铠', 0)
        assert main.gear_quality_read().cn == '新手'
        assert main.replace_is_equipped() is True

    @image('planner/gear_replace_short.webp')
    def test_gear_title_short(self, main: Planner):
        assert main.replace_tab_read() == '头饰'
        assert main.gear_title_read() == ('望月之芳', 1)
        assert main.gear_quality_read().cn == '史诗'
        assert main.replace_is_equipped() is True

    @image('planner/soul_replace_empty.webp')
    def test_empty_soul_slot(self, main: Planner):
        # Empty slot previews an unequipped bag 灵子 with bottom button 装备 (must not be counted)
        assert main.replace_tab_read() == '灵子'
        assert main.replace_is_equipped() is False

    def test_parse(self):
        assert parse_gear_title('卓行先锋之戒+12') == ('卓行先锋之戒', 12)
        assert parse_gear_title('无名') == ('无名', 0)

    def test_star_peek_ignores_ocr_and_spark_noise(self, clock, monkeypatch):
        # Live 12-05: 瞭/燎/撩 and spark OCR 1/7/人/X on already-slotted circles used to reset stability for 12s
        main = Planner(Config('template'), device=SimDevice(clock))
        monkeypatch.setattr(main, '_character_tab', lambda check_asset, tab_button: True)
        frames = iter([
            (5, [('', ''), ('一', ''), ('', ''), ('A', ''), ('O', '')]),
            (5, [('', '瞭亮的胜利·辉'), ('1', '金穂满盈·辉'), ('1', '狼神之影·辉'),
                 ('', '雾月之心·辉'), ('1', '妙笔丹青·辉')]),
            (5, [('', '瞭亮的胜利·辉'), ('1', '金穂满盈·辉'), ('7', '狼神之影·辉'),
                 ('', '雾月之心-辉'), ('', '妙笔舟青·辉')]),
            (5, [('', '燎亮的胜利·辉'), ('1', '金穂满盈·辉'), ('人', '狼神之影·辉'),
                 ('', '雾月之心·辉'), ('', '妙笔丹青·辉')]),
            (5, [('', '撩亮的胜利·辉'), ('1', '金穂满盈·辉'), ('X', '狼神之影·辉'),
                 ('', '雾月之心·辉'), ('', '妙笔丹青·辉')]),
            (5, [('', '撩亮的胜利·辉'), ('1', '金穂满盈·辉'), ('X', '狼神之影·辉'),
                 ('', '雾月之心·辉'), ('', '妙笔丹青·辉')]),
        ])
        reads = []

        def fake_star_read():
            reads.append(next(frames))
            return reads[-1]

        monkeypatch.setattr(main, 'star_read', fake_star_read)
        assert main.star_peek() == StarState(rank=5, slotted=(True, True, True, True, True))
        assert len(reads) <= 5
        assert star_key(*reads[1]) == star_key(*reads[2]) == star_key(*reads[3]) == star_key(*reads[4])


class TestBagStock:
    def test_parse_uni(self):
        assert parse_uni('1m') == 1_000_000
        assert parse_uni('1.5M') == 1_500_000
        assert parse_uni('500k') == 500_000
        assert parse_uni('437242') == 437242
        assert parse_uni('') == 0

    @image('item/bag.webp')
    def test_plain_uni_pill(self, main: Planner):
        assert OCR_BAG_UNI.ocr_single_line(main.device.image) == 437242
        assert BAG_SUB_TAB.get(main) == 'special'

    @image('planner/bag_sub_1.webp')
    def test_sub_tab_1(self, main: Planner):
        assert BAG_SUB_TAB.get(main) == 'special'
        assert OCR_BAG_UNI.ocr_single_line(main.device.image) == 1_000_000
        box = resolve_rune_box(OCR_BAG_DETAIL_TITLE.ocr_single_line(main.device.image))
        assert box is not None and box.cn == '高级星赐启辉礼盒'
        cells = ItemIcon(Item.find(1520001)).find_all(main.device.image, tuple(BAG_GRID.area), SCALE_BAG)
        assert [Digit(count_area(b), name='BagCount').ocr_single_line(main.device.image) for b in cells] == [19, 50, 1]

    @image('planner/bag_sub_1_box2.webp')
    def test_sub_tab_1_box2(self, main: Planner):
        box = resolve_rune_box(OCR_BAG_DETAIL_TITLE.ocr_single_line(main.device.image))
        assert box is not None and box.cn == '中级星赐启辉礼盒'

    @image('planner/bag_sub_2_scroll.webp')
    def test_sub_tab_2_scroll_unclipped(self, main: Planner):
        assert BAG_SUB_TAB.get(main) == 'material'
        items = [exp.item_keyword for exp in ExpItem.instances.values()]
        counts = {item.cn: count for item, count in main.bag_counts(items).items()}
        assert counts == {
            '淡味星语果': 190,
            '微甜星语果': 218,
            '清甜星语果': 10,
            '纯澈的星脉结晶': 26,
            '清莹的星脉结晶': 35,
            '普通的星脉结晶': 4,
        }

    @image('planner/bag_sub_2.webp')
    def test_sub_tab_2_skips_clipped_row(self, main: Planner):
        assert BAG_SUB_TAB.get(main) == 'material'
        items = [exp.item_keyword for exp in ExpItem.instances.values()]
        counts = {item.cn: count for item, count in main.bag_counts(items).items()}
        assert counts == {
            '纯澈的星脉结晶': 26,
            '清莹的星脉结晶': 35,
            '普通的星脉结晶': 4,
            '清甜星语果': 10,
        }

    @image('planner/bag_sub_2_down.webp')
    def test_sub_tab_2_runes(self, main: Planner):
        assert BAG_SUB_TAB.get(main) == 'material'
        runes = [Item.find(r.item) for r in TalentRune.instances.values()]
        counts = {item.cn: count for item, count in main.bag_counts(runes).items()}
        assert counts['嘹亮的胜利·烁'] == 9
        assert counts['狼神之影·烁'] == 6
        assert counts['狼神之影·荧'] == 32
        assert counts['初始的星光·荧'] == 34

    @image('planner/bag_sub_3.webp')
    def test_sub_tab_3(self, main: Planner):
        assert BAG_SUB_TAB.get(main) == 'gather'

    @image('planner/bag_sub_4.webp')
    def test_sub_tab_4(self, main: Planner):
        assert BAG_SUB_TAB.get(main) == 'potion'

    def test_bag_box_switch_and_selection_frame(self, clock):
        img0 = image_load(os.path.join(ROOT, 'collection', 'planner', 'bag_sub_1.webp'))
        img1 = image_load(os.path.join(ROOT, 'collection', 'planner', 'bag_sub_1_box2.webp'))
        cells = sorted(
            ItemIcon(Item.find(1520001)).find_all(img0, tuple(BAG_GRID.area), SCALE_BAG),
            key=lambda b: (b.area[1] // 40, b.area[0]),
        )
        assert [is_cell_selected(img0, c) for c in cells] == [True, False, False]
        assert [is_cell_selected(img1, c) for c in cells] == [False, True, False]

        class BoxSwitchDevice(SimDevice):
            selected = 0

            def render(self):
                return img1 if self.selected else img0

            def on_click(self, button):
                if button.name == 'BAG_BOX_1':
                    self.selected = 1

        device = BoxSwitchDevice(clock)
        main = Planner(Config('template'), device=device)
        box0, count0 = main.bag_box_read(ClickButton(cells[0].area, name='BAG_BOX_0'))
        assert (box0.cn, count0) == ('高级星赐启辉礼盒', 19)
        assert not device.clicks
        box1, count1 = main.bag_box_read(ClickButton(cells[1].area, name='BAG_BOX_1'))
        assert (box1.cn, count1) == ('中级星赐启辉礼盒', 50)
        assert [b.name for b in device.clicks] == ['BAG_BOX_1']

    def test_bag_scan_boxes_reads_third_box_within_interval(self, clock, monkeypatch):
        # Live 12-05 Run 1: all cells shared ICON_Item_1520001 and interval=1.5 skipped clicking box 3,
        # misattributing box 3's 1 count onto 中级星赐启辉礼盒 (50 + 1 = 51)
        base = image_load(os.path.join(ROOT, 'collection', 'planner', 'bag_sub_1.webp'))
        cells = sorted(
            ItemIcon(Item.find(1520001)).find_all(base, tuple(BAG_GRID.area), SCALE_BAG),
            key=lambda b: (b.area[1] // 40, b.area[0]),
        )
        frames = {}
        for idx, cell in enumerate(cells):
            frame = base.copy()
            for j, c in enumerate(cells):
                x1, y1, x2, _ = c.area
                frame[y1 - 18:y1 - 16, x1 + 10:x2 - 10] = 230 if j == idx else 40
            frames[idx] = frame

        titles = ('高级星赐启辉礼盒', '中级星赐启辉礼盒', '初级星赐启辉礼盒')

        class ThreeBoxDevice(SimDevice):
            screenshot_cost = 0.1
            selected = 0
            queued_title = 0
            title_idx = 0

            def render(self):
                return frames[self.selected]

            def on_click(self, button):
                if button.name.startswith('BAG_BOX_'):
                    self.selected = int(button.name.rsplit('_', 1)[1])

            def screenshot(self):
                # Right-panel title lags 1 screenshot behind the cell selection border
                self.title_idx = self.queued_title
                self.queued_title = self.selected
                return super().screenshot()

        device = ThreeBoxDevice(clock)
        main = Planner(Config('template'), device=device)
        monkeypatch.setattr(planner_stock.BAG_SUB_TAB, 'set', lambda state, main=None: True)
        monkeypatch.setattr(main, 'wait_until_stable', lambda *args, **kwargs: None)
        monkeypatch.setattr(OCR_BAG_DETAIL_TITLE, 'ocr_single_line', lambda image: titles[device.title_idx])

        counts, full = main.bag_scan_boxes()
        got = {kw.cn: count for kw, count in counts.items()}
        assert full
        assert got == {'高级星赐启辉礼盒': 19, '中级星赐启辉礼盒': 50, '初级星赐启辉礼盒': 1}
        assert [b.name for b in device.clicks] == ['BAG_BOX_1', 'BAG_BOX_2']

    def test_bag_scan_on_a_busy_host_reads_the_last_view(self, clock, monkeypatch):
        # Live 12-23: 42 s for each view, the limit of 90 s ended the scan before its third view, 8 runes were "gone"
        items = [Item.find(TalentRune.find(i).item) for i in (42, 35)] + [Item.find('淡味星语果')]
        page = [0]

        class BusyDevice(SimDevice):
            screenshot_cost = 1.0

        main = Planner(Config('template'), device=BusyDevice(clock))

        def slow_counts(wanted):
            clock.sleep(42)
            return {items[1]: 7} if page[0] == 5 and items[1] in wanted else {}

        def drag(_main):
            moved = page[0] < 5
            page[0] += moved
            return moved

        monkeypatch.setattr(main, 'bag_counts', slow_counts)
        monkeypatch.setattr(BAG_LIST, 'drag', drag)
        assert main.bag_scan(items) == ({items[1]: 7}, True)

    def test_bag_scan_ends_on_a_list_that_never_stops(self, clock, monkeypatch):
        class BusyDevice(SimDevice):
            screenshot_cost = 3.0

        main = Planner(Config('template'), device=BusyDevice(clock))
        views = []
        monkeypatch.setattr(main, 'bag_counts', lambda wanted: views.append(1) or {})
        monkeypatch.setattr(BAG_LIST, 'drag', lambda _main: True)
        assert main.bag_scan([Item.find('淡味星语果')]) == ({}, False)
        assert len(views) <= planner_stock.BAG_VIEWS + 1

    def test_bag_scan_retries_single_dropped_drag(self, clock, monkeypatch):
        # Live 12-05 Run 1: a single [BAG_LIST] not moved stopped scanning before lower-row runes
        exp_a = Item.find('淡味星语果')
        rune_b = Item.find(TalentRune.find(42).item)  # 蝶影幻梦·烁
        rune_c = Item.find(TalentRune.find(35).item)  # 垂光镇厄·辉

        page = [0]
        drags = [0, None, 0, None, None, None]
        seen_targets = []

        class BagScrollDevice(SimDevice):
            screenshot_cost = 1.0

        main = Planner(Config('template'), device=BagScrollDevice(clock))

        def fake_bag_counts(items):
            seen_targets.append([item.id for item in items])
            if page[0] == 0 and exp_a in items:
                return {exp_a: 192}
            if page[0] == 2 and rune_b in items:
                return {rune_b: 12}
            return {}

        def fake_drag(_main, p1, p2, slow=False):
            moved = drags.pop(0)
            page[0] += moved is not None
            return moved

        monkeypatch.setattr(main, 'bag_counts', fake_bag_counts)
        monkeypatch.setattr(BAG_LIST, '_drag', fake_drag)

        got = main.bag_scan([exp_a, rune_b, rune_c])
        assert got == ({exp_a: 192, rune_b: 12}, True)
        assert not drags
        # Already-read exp_a is skipped from later pages once counted
        assert exp_a.id in seen_targets[0]
        assert all(exp_a.id not in ids for ids in seen_targets[1:])


def test_planner_add_plans_each_character_once(monkeypatch):
    main = Planner(Config('template'), device=SimDevice())
    known = {'米蒂': CharacterState(name='米蒂', level=1, exp=0)}
    monkeypatch.setattr(main, 'planner_find_character', lambda name, names, reset_scroll: (known.get(name), None))
    states, targets = [CharacterState(name='末音', level=70, exp=0)], [Targets()]
    main.planner_add(['末音', '米蒂', '米蒂', '艾妮丝'], states, targets, 'test')
    assert [s.name for s in states] == ['末音', '米蒂'] and len(targets) == 2


class TestPartialBag:
    """A bag not read to its end is never the stock of the plan"""
    RUNE, FRUIT = ('common_item', 1533002), ('common_item', 1500001)

    def run(self, monkeypatch, old, full):
        main = Planner(Config('template'), device=SimDevice())
        saved, delays = [], []
        read = {UNI: 500, self.FRUIT: 3}
        monkeypatch.setattr(main, 'player_level_get', lambda: 60)
        monkeypatch.setattr(main, 'planner_characters',
                            lambda: ([CharacterState(name='末音', level=70, exp=0)], [Targets()]))
        monkeypatch.setattr(main, 'planner_stock', lambda *args, **kwargs: (dict(read), full))
        monkeypatch.setattr(main, 'planner_dashboard', lambda values: None)
        monkeypatch.setattr(main, 'ui_goto_main', lambda: None)
        monkeypatch.setattr(main.config, 'task_delay', lambda **kwargs: delays.append(kwargs))
        monkeypatch.setattr(planner_task, 'plan_load', lambda config: old)
        monkeypatch.setattr(planner_task, 'plan_save', lambda config, plan: saved.append(plan))
        monkeypatch.setattr(planner_task, 'particle_amounts', lambda config: {705: 9})
        Planner.run.__wrapped__(main) if hasattr(Planner.run, '__wrapped__') else main.run()
        return Plan.from_json(saved[0].to_json()), delays[-1]

    def test_full(self, monkeypatch):
        plan, delay = self.run(monkeypatch, Plan(stock={self.RUNE: 4}), True)
        assert plan.stock == {UNI: 500, self.FRUIT: 3, ('currency', 705): 9} and not plan.partial
        assert delay == {'server_update': True}

    def test_partial_keeps_the_last_full_one(self, monkeypatch):
        old = Plan(stock={self.RUNE: 4, self.FRUIT: 5, UNI: 900})
        plan, delay = self.run(monkeypatch, old, False)
        assert plan.stock == {self.RUNE: 4, self.FRUIT: 5, UNI: 500, ('currency', 705): 9} and plan.partial
        assert delay == {'minute': PARTIAL_RETRY, 'server_update': True}
        # The second in a row: the stock is still the one of the full read, the next scan is the one of the next day
        plan, delay = self.run(monkeypatch, plan, False)
        assert plan.stock[self.RUNE] == 4 and plan.partial and delay == {'server_update': True}

    def test_partial_without_an_earlier_one(self, monkeypatch):
        plan, _ = self.run(monkeypatch, None, False)
        assert plan.stock[self.FRUIT] == 3 and plan.partial

    def test_box_not_read(self, clock, monkeypatch):
        main = Planner(Config('template'), device=SimDevice(clock))
        cell = ClickButton((120, 150, 180, 210), name='ICON')
        monkeypatch.setattr(planner_stock.BAG_SUB_TAB, 'set', lambda state, main=None: True)
        monkeypatch.setattr(main, 'wait_until_stable', lambda *args, **kwargs: None)
        monkeypatch.setattr(planner_stock, 'ItemIcon',
                            lambda item: SimpleNamespace(find_all=lambda *args: [cell]))
        monkeypatch.setattr(planner_stock, 'is_cell_selected', lambda image, button: True)
        for title, full in (('', False), ('别的箱子', True)):
            monkeypatch.setattr(OCR_BAG_DETAIL_TITLE, 'ocr_single_line', lambda image: title)
            assert main.bag_scan_boxes() == ({}, full)
