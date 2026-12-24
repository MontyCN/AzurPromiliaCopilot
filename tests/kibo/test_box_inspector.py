from dataclasses import replace

import numpy as np
import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from assets.kibo.box.asset import BOX_DIALOG_CHECK, RELEASE_MODE_CHECK, RELEASE_PAGE_CANCEL, RELEASE_PAGE_CHECK
from module.base.button import get_button
from module.base.lang import set_game_lang
from module.config.config import Config
from tasks.base.ui import UI
from tasks.kibo.box_inspector import (
    KIBO_GRADE_POS,
    KIBO_GRID_COLS,
    KIBO_GRID_ROWS,
    KIBO_LOCK_BUTTON,
    KIBO_RELEASE_BUTTON,
    KIBO_RELEASE_CONFIRM,
    UNKNOWN_PILL,
    KiboBoxInspector,
    kibo_factor_chips,
    kibo_factor_list,
    kibo_factor_names,
    kibo_inspector_is_locked,
    kibo_name_again,
    kibo_panel_score,
    kibo_parse_name_level,
    kibo_parse_release_count,
    kibo_parse_stat_grade,
    kibo_read_inspector,
    kibo_read_release_count,
    kibo_slot_button,
    kibo_slot_center,
    kibo_slot_has_crown,
    kibo_slot_is_locked,
    kibo_slot_is_occupied,
    kibo_slot_is_selected,
    kibo_slot_release_status,
    kibo_slot_score,
    kibo_stat_grade,
    release_page_scores,
)
from tasks.kibo.box_rules import BoxReleasePolicy, KiboRecord, evaluate_kibo
from tests.home.test_sale import collection
from tests.sim import SimDevice


def test_grid_geometry_6x5():
    assert KIBO_GRID_COLS == 6 and KIBO_GRID_ROWS == 5
    assert kibo_slot_center(0, 0) == (125, 115)
    assert kibo_slot_center(1, 4) == (541, 225)
    btn = kibo_slot_button(2, 0)
    assert btn.area == (93, 303, 157, 367)


def test_parse_stat_grade_and_name_level():
    assert kibo_parse_stat_grade('C7,936') == 'C'
    assert kibo_parse_stat_grade('A441') == 'A'
    assert kibo_parse_stat_grade('A38.5%') == 'A'
    assert kibo_parse_stat_grade('SSS12,340') == 'SSS'
    assert kibo_parse_stat_grade('SS 900') == 'SS'
    assert kibo_parse_stat_grade('1234') == ''
    assert kibo_parse_name_level(['菜鸡', '50/60']) == ('菜鸡', 50)
    assert kibo_parse_name_level(['异色幻蝶 40/60']) == ('异色幻蝶', 40)


def test_lock_pixel_detectors():
    blank = np.full((720, 1280, 3), 175, dtype=np.uint8)
    assert not kibo_inspector_is_locked(blank)
    assert not kibo_slot_is_locked(blank, 1, 4)

    # Paint a golden padlock inside inspector lock ROI and grid cell (1, 4) bottom-right
    locked = blank.copy()
    x1, y1, x2, y2 = KIBO_LOCK_BUTTON.area
    locked[y1 + 5:y1 + 15, x1 + 5:x1 + 15] = (240, 195, 50)
    cx, cy = kibo_slot_center(1, 4)
    locked[cy + 12:cy + 24, cx + 30:cx + 42] = (240, 195, 50)
    assert kibo_inspector_is_locked(locked)
    assert kibo_slot_is_locked(locked, 1, 4)
    assert not kibo_slot_is_locked(locked, 0, 1)


def test_read_inspector_integrates_with_box_rules():
    img = np.full((720, 1280, 3), 175, dtype=np.uint8)
    fake_ocr = {
        'KiboNameLvl': ['菜鸡', '50/60'],
        'KiboStat_hp': ['C7,936'],
        'KiboStat_atk': ['A441'],
        'KiboStat_def': ['C230'],
        'KiboStat_mdef': ['C179'],
        'KiboStat_crit': ['A38.5%'],
        'KiboStat_spd': ['C139'],
    }
    factors = {(898, 555): '愉快·优良', (1100, 555): '坚毅·普通', (898, 585): '斗士·普通'}
    for x, y in factors:
        # a chip is no flat ground
        img[y + 5:y + 19, x - 66:x + 30] = (90, 120, 250)

    def ocr(area, name):
        return [factors[area[:2]]] if name == 'KiboFactor' else fake_ocr.get(name, [])

    rec = kibo_read_inspector(
        img,
        slot_index=0,
        row=0,
        col=0,
        ocr_fn=ocr,
    )
    assert rec.species_name == '菜鸡'
    assert rec.level == 50
    assert rec.stats == {'hp': 'C', 'atk': 'A', 'def': 'C', 'mdef': 'C', 'crit': 'A', 'spd': 'C'}
    assert rec.genes == ['愉快·优良', '坚毅·普通', '斗士·普通']
    assert rec.is_locked is False

    # Shiny species name auto-triggers hard lock in evaluate_kibo
    fake_ocr['KiboNameLvl'] = ['异色幻蝶', '30/60']
    shiny_rec = kibo_read_inspector(
        img,
        slot_index=1,
        ocr_fn=ocr,
    )
    dec = evaluate_kibo(shiny_rec, policy=BoxReleasePolicy())
    assert dec.keep is True and dec.lock is True


def test_occupied_release_count_and_status_pills():
    assert kibo_parse_release_count('已选:0') == 0
    assert kibo_parse_release_count('已选：3') == 3
    assert kibo_parse_release_count('普通文本') is None

    # Uniform parchment slot -> empty; colorful kibo portrait -> occupied
    parchment = np.full((720, 1280, 3), 210, dtype=np.uint8)
    assert not kibo_slot_is_occupied(parchment, 0, 0)
    assert not kibo_slot_has_crown(parchment, 1, 2)
    img = parchment.copy()
    cx, cy = kibo_slot_center(1, 2)
    img[cy - 20:cy, cx - 20:cx] = (30, 120, 220)
    img[cy:cy + 20, cx:cx + 20] = (240, 220, 190)
    assert kibo_slot_is_occupied(img, 1, 2)

    def pill(text):
        return kibo_slot_release_status(parchment, 0, 0, ocr_fn=lambda a, n: [text])

    assert [pill(t) for t in ('特殊', '家园中', '出战中', '420', '')] == ['特殊', '家园中', '出战中', '', '']
    assert [pill(t) for t in ('農園内', '出撃中', '騎乗中', '編成中')] == [
        '家园中', '出战中', '骑乘中', '编队中']
    # any other word under a slot protects it as well, and so does a pill that is not read
    assert pill('展示中') == UNKNOWN_PILL
    img[cy + 45:cy + 63, cx - 40:cx + 40] = (190, 205, 220)
    assert kibo_slot_release_status(img, 1, 2, ocr_fn=lambda a, n: []) == UNKNOWN_PILL


def test_a_player_name_is_no_species():
    img = np.full((720, 1280, 3), 175, dtype=np.uint8)
    names = {}
    for name in ('菜鸡', '我的菜鸡', '大宝贝', '異彩のモルフォーレ70', '莲尾狐'):
        rec = kibo_read_inspector(img, ocr_fn=lambda area, n: [name] if n == 'KiboNameLvl' else [])
        names[name] = ('name' not in rec.unread, rec.is_shiny)
    assert names == {'菜鸡': (True, False), '我的菜鸡': (False, False), '大宝贝': (False, False),
                     '異彩のモルフォーレ70': (True, True), '莲尾狐': (True, False)}


class BoxSim(SimDevice):
    """
    One box: `kibo` {slot: panels}, a panel is what one read of the slot gives, the last one stays. The panel follows
    a tap after `lag` screenshots, the pages of the 放生 mode after `slow` seconds.
    """

    def __init__(self, clock, kibo, lag=0, asks=(), slow=0., monkeypatch=None):
        self.kibo = {slot: list(panels) for slot, panels in kibo.items()}
        self.lag = lag
        self.asks = asks
        self.slow, self.queue = slow, []
        self.selected, self.shown, self.wait = None, None, 0
        self.release, self.picked, self.dialog, self.pills = False, [], None, {}
        # The page 放生确认 never opens, or shows other scores
        self.silent, self.page_scores, self.confirm_taps = False, None, 0
        # Taps that hit what lies at the same place on another state: 快速选择, 喂食
        self.stray = []
        # The letters of the panel are not to be seen
        self.faded = False
        self.reads = []
        self._img = np.full((720, 1280, 3), 180, dtype=np.uint8)
        super().__init__(clock)
        base = 'tasks.kibo.box_inspector.'
        monkeypatch.setattr(base + 'kibo_read_release_count',
                            lambda img, ocr_fn=None: len(self.picked) if self.release and not self.dialog else None)
        monkeypatch.setattr(base + 'kibo_slot_release_status', lambda img, r, c: self.pills.get((r, c), ''))
        monkeypatch.setattr(base + 'kibo_slot_is_selected', lambda img, r, c: self.selected == (r, c))
        monkeypatch.setattr(base + 'kibo_slot_score', lambda img, r, c: 1000 + 10 * r + c)
        monkeypatch.setattr(base + 'kibo_panel_score',
                            lambda img: 1000 + 10 * self.shown[0] + self.shown[1] if self.shown else 0)
        monkeypatch.setattr(base + 'kibo_stat_grade', lambda img, stat: '' if self.faded else 'C')
        monkeypatch.setattr(base + 'kibo_read_inspector', self.read)
        monkeypatch.setattr(base + 'box_occupied_slots', lambda img: sorted(self.kibo))
        monkeypatch.setattr(base + 'kibo_slot_is_locked', lambda img, r, c: False)
        monkeypatch.setattr(base + 'kibo_slot_has_pill', lambda img, r, c: (r, c) in self.pills)
        monkeypatch.setattr(base + 'release_page_scores', lambda img: sorted(
            1000 + 10 * r + c for r, c in self.picked) if self.page_scores is None else self.page_scores)

    def after(self, **state):
        self.queue.append((self.clock.now + self.slow, state))

    def read(self, image, slot_index=0, row=None, col=None):
        assert self.shown == (row, col), 'the panel of another kibo was read'
        self.reads.append((row, col))
        panels = self.kibo[(row, col)]
        rec = panels.pop(0) if len(panels) > 1 else panels[0]
        return replace(rec, slot_index=slot_index)

    def render(self):
        while self.queue and self.queue[0][0] <= self.clock.now:
            for key, value in self.queue.pop(0)[1].items():
                setattr(self, key, value)
        if self.wait:
            self.wait -= 1
        else:
            self.shown = self.selected
        return self._img

    def on_click(self, button):
        name = getattr(button, 'name', '')
        slot = next((s for s in self.kibo if kibo_slot_button(*s).name == name), None)
        if name == KIBO_RELEASE_BUTTON.name:
            if self.release:
                self.stray.append('quick')
            self.after(release=True)
        elif name == 'RELEASE_MODE_CHECK':
            if not self.release:
                self.stray.append('feed')
            self.after(release=False, picked=[])
        elif name == 'RELEASE_PAGE_CANCEL':
            assert self.dialog == 'release'
            self.after(dialog=None)
        elif name == KIBO_RELEASE_CONFIRM.name:
            self.confirm_taps += 1
            if not self.silent:
                self.after(dialog='release')
        elif slot and self.release:
            if slot in self.asks:
                self.dialog = 'ask'
            else:
                self.after(picked=[*self.picked, slot])
                self.selected, self.wait = slot, self.lag
        elif slot:
            self.selected, self.wait = slot, self.lag
        else:
            raise AssertionError(f'{button} tapped')


class SimBox(KiboBoxInspector):
    """The dialogs of the simulated box"""

    # As if a release was proven: the page is confirmed
    releases = False

    def appear(self, button, *args, **kwargs):
        device = self.device
        return {'POPUP_CONFIRM': device.dialog == 'ask', 'RELEASE_PAGE_CHECK': device.dialog == 'release',
                'BOX_DIALOG_CHECK': device.dialog == 'release',
                'RELEASE_MODE_CHECK': device.release and not device.dialog}[button.name]

    def ui_page_appear(self, page, interval=0):
        return not self.device.dialog

    def dialog_text(self):
        return '该奇波为特殊个体，是否要选择放生？'

    def box_release_confirm(self, scores):
        assert not super().box_release_confirm(scores)
        if self.releases and self.device.dialog == 'release':
            for slot in self.device.picked:
                self.device.kibo.pop(slot)
            self.device.picked, self.device.dialog = [], None
            return True
        return False

    def handle_popup_cancel(self, interval=2):
        self.device.dialog = None
        return True


def plain(**changes):
    base = dict(species_id=500001, species_name='迅狼', genes=['勇敢·普通'], level=2,
                stats={k: 'C' for k in ('hp', 'atk', 'def', 'mdef', 'crit', 'spd')})
    return KiboRecord(**{**base, **changes})


@pytest.fixture
def box(clock, monkeypatch):
    def make(kibo, **kwargs):
        device = BoxSim(clock, kibo, monkeypatch=monkeypatch, **kwargs)
        main = SimBox(Config('template'), device=device)
        main.device.screenshot()
        return main
    return make


class TestInspect:
    def test_waits_for_the_panel_of_the_tapped_kibo(self, box):
        main = box({(0, 0): [plain()], (0, 1): [plain(level=9)]}, lag=6)
        assert main.box_inspect_slot(0, 0).level == 2
        assert main.box_inspect_slot(0, 1).level == 9

    def test_a_part_not_read_is_read_again(self, box):
        main = box({(0, 0): [plain(unread=('grades',)), plain()]})
        assert not main.box_inspect_slot(0, 0).unread
        main = box({(0, 0): [plain(unread=('factors',))]})
        assert main.box_inspect_slot(0, 0).unread == ('factors',)
        assert len(main.device.reads) == 3

    def test_a_panel_that_never_shows_the_kibo(self, box):
        main = box({(0, 0): [plain()]}, lag=10 ** 6)
        assert main.box_inspect_slot(0, 0).unread == ('panel',)


class TestRelease:
    ROW = {(0, 0): [plain()], (0, 1): [plain()], (0, 2): [plain()]}

    def release(self, main, slots, **kwargs):
        cands = [(r, c, main.box_inspect_slot(r, c), 1000 + 10 * r + c) for r, c in slots]
        gone = main.box_safe_release(cands, **{'dry_run': False, **kwargs})
        assert not main.device.release and not main.device.picked and not main.device.dialog
        assert not main.device.stray
        return gone

    @pytest.mark.parametrize('slow', [0., 1.5, 6.])
    def test_the_page_is_compared_and_cancelled(self, box, slow):
        main = box(self.ROW, slow=slow)
        assert self.release(main, [(0, 0), (0, 1)], dry_run=True) == 0
        assert main.device.confirm_taps == 0
        assert self.release(main, [(0, 0), (0, 1)]) == 0
        assert main.device.confirm_taps == 1 and len(main.device.kibo) == 3

    @pytest.mark.parametrize('slow', [0., 6.])
    def test_what_is_gone_is_counted(self, box, slow):
        main = box(self.ROW, slow=slow)
        main.releases = True
        assert self.release(main, [(0, 0), (0, 1)]) == 2
        assert list(main.device.kibo) == [(0, 2)]

    @pytest.mark.parametrize('scores', [[], [1000], [1000, 1002], [1000, 1000, 1001]])
    def test_a_page_that_differs(self, box, scores, monkeypatch):
        main = box(self.ROW)
        main.device.page_scores = scores
        lines = []
        monkeypatch.setattr('tasks.kibo.box_inspector.logger.warning', lines.append)
        assert self.release(main, [(0, 0), (0, 1)]) == 0
        assert '不符' in lines[-1]

    def test_a_second_read_that_differs_keeps_the_kibo(self, box):
        main = box({(0, 0): [plain(), plain(genes=['勇敢·普通', '全能'])], (0, 1): [plain()]})
        main.releases = True
        assert self.release(main, [(0, 0), (0, 1)]) == 1
        assert list(main.device.kibo) == [(0, 0)]

    def test_another_score_keeps_the_kibo(self, box):
        main = box(self.ROW)
        cands = [(0, 0, main.box_inspect_slot(0, 0), 999)]
        assert not main.box_safe_release(cands, dry_run=False) and not main.device.confirm_taps

    @pytest.mark.parametrize('change', [
        {'level': 3}, {'species_name': '菜鸡'}, {'genes': ['全能']}, {'stats': {'hp': 'S'}}])
    def test_another_kibo_on_the_panel_cancels_all(self, box, change):
        # read twice as planned, another one once it is selected
        main = box({(0, 0): [plain()], (0, 1): [plain(), plain(), plain(**change)]})
        main.releases = True
        assert self.release(main, [(0, 0), (0, 1)]) == 0
        assert len(main.device.kibo) == 2 and not main.device.confirm_taps

    def test_pill_and_question_of_the_game_keep_the_kibo(self, box):
        main = box({(0, 0): [plain()], (0, 1): [plain()], (0, 2): [plain()]}, asks=[(0, 1)])
        main.device.pills = {(0, 0): UNKNOWN_PILL}
        main.releases = True
        assert self.release(main, [(0, 0), (0, 1), (0, 2)]) == 1
        assert sorted(main.device.kibo) == [(0, 0), (0, 1)]

    def test_a_panel_whose_letters_never_show_is_read_all_the_same(self, box):
        main = box({(0, 0): [plain()]})
        main.device.faded = True
        assert main.box_inspect_slot(0, 0).species_name == '迅狼'

    def test_the_bar_is_tapped_once_when_no_page_shows(self, box):
        main = box({(0, 0): [plain()]})
        main.device.silent = True
        assert self.release(main, [(0, 0)]) == 0
        assert main.device.confirm_taps == 1 and main.device.kibo

    def test_a_mode_that_stays_is_left_through_the_main_screen(self, box):
        main = box({(0, 0): [plain()]})
        main.device.release = True
        main.device.on_click = lambda button: None
        way = []
        main.ui_goto_main = lambda: way.append('main')
        main.ui_ensure = way.append
        main.box_release_close()
        assert len(main.device.clicks) == 1 and way[0] == 'main' and len(way) == 2


class TestFrames:
    @image('kibo_grow/box_mutation.webp')
    def test_whole_panel(self, main: UI):
        frame = main.device.image
        assert kibo_slot_is_selected(frame, 0, 4) and not kibo_slot_is_selected(frame, 1, 0)
        assert kibo_slot_score(frame, 0, 4) == kibo_panel_score(frame) == 6367
        rec = kibo_read_inspector(frame, row=0, col=4)
        assert rec.species_name == '小夜蝠' and rec.unread == () and len(rec.genes) == 3
        assert rec.has_gold_factor and not rec.has_crown

    @image('kibo/box_grade_ss.webp')
    def test_grades_by_their_letters(self, main: UI):
        # 「SS 132」 is read as $132 by the OCR
        grades = {stat: kibo_stat_grade(main.device.image, stat) for stat in KIBO_GRADE_POS}
        assert grades == {'hp': 'D', 'atk': 'C', 'def': 'SS', 'mdef': 'A', 'crit': 'F', 'spd': 'B'}
        assert not kibo_stat_grade(np.full((720, 1280, 3), 200, np.uint8), 'hp')

    @image('kibo/box_factor_list.webp')
    def test_name_read_again_without_crown_and_pencil(self, main: UI):
        assert kibo_name_again(main.device.image, '莲尾狐') == '蓬尾狐'
        assert kibo_name_again(main.device.image, '大宝贝') == ''

    @image('kibo/box_last_row.webp')
    def test_slot_at_the_corner_is_selected(self, main: UI):
        frame = main.device.image
        assert [(r, c) for r in range(5) for c in range(6) if kibo_slot_is_selected(frame, r, c)] == [(4, 0)]
        assert not kibo_factor_list(frame)

    @image('kibo/box_factor_new.webp')
    def test_factor_the_tables_do_not_have(self, main: UI):
        rec = kibo_read_inspector(main.device.image, row=3, col=1)
        assert rec.genes == ['顽强斗志', '机敏·优良', '莽撞', '认真·卓越'] and not rec.unread

    @image('kibo/box_factor_list.webp')
    def test_factors_of_the_open_list(self, main: UI):
        frame = main.device.image
        found = kibo_factor_list(frame)
        assert [chip for _, chip in found] == ['other'] * 8
        assert kibo_factor_names(frame, [area for area, _ in found]) == [
            '开朗·优良', '斗士·普通', '敏锐·普通', '顽强·普通', '茁壮·优良', '执著·优良', '洞察力·优良', '灵巧·优良']

    @image('kibo/box_factor_list.webp')
    def test_the_list_completes_a_kibo(self, main: UI, clock):
        class Panel(SimDevice):
            opened, taps = False, []

            def render(self):
                return frame if self.opened else closed

            def on_click(self, button):
                self.taps.append(button.name)
                self.opened = button.name == 'KIBO_FACTOR_OPEN'

        frame = main.device.image
        closed = frame.copy()
        closed[280:700, 226:740] = 90
        box = KiboBoxInspector(config=main.config, device=Panel(clock))
        box.device.screenshot()
        rec = plain(genes=['开朗·优良'], unread=('factors',))
        box.box_factor_list(rec)
        assert len(rec.genes) == 8 and rec.unread == () and box.device.taps == ['KIBO_FACTOR_OPEN', 'KIBO_FACTOR_CLOSE']

    @image('kibo/jp_box.webp')
    def test_jp_special_with_more_factors_than_shown(self, main: UI):
        set_game_lang('jp')
        try:
            frame = main.device.image
            rec = kibo_read_inspector(frame, row=0, col=0)
            # 異彩のモルフォーレ, a rainbow crown, 鋭敏・卓越 in gold in the row the panel cuts off
            assert rec.is_shiny and rec.has_crown and 'factors' in rec.unread
            assert kibo_factor_chips(frame)[2] == ['other', 'gold']
            assert evaluate_kibo(rec).lock
        finally:
            set_game_lang('cn')

    @image('kibo/jp_box.webp')
    def test_gold_crowns_of_the_slots(self, main: UI):
        crowns = [(r, c) for r in range(5) for c in range(6) if kibo_slot_has_crown(main.device.image, r, c)]
        assert crowns == [(0, 3), (0, 4), (0, 5), *((1, c) for c in range(6))]


class TestReleaseModeJP:
    @image('kibo/jp_release_mode.webp')
    def test_selected_count_in_the_release_button(self, main: UI):
        set_game_lang('jp')
        try:
            assert kibo_read_release_count(main.device.image) == 0
            pills = {(r, c): kibo_slot_release_status(main.device.image, r, c) for r in range(5) for c in range(6)}
            assert [pills[(0, c)] for c in range(6)] == ['骑乘中', '特殊', '家园中', '', '', '']
            assert [pills[(1, c)] for c in range(6)] == ['家园中', '', '', '出战中', '', '特殊']
            assert sum(1 for pill in pills.values() if pill) == 16
        finally:
            set_game_lang('cn')

    def test_misread_pill(self):
        image = np.zeros((720, 1280, 3), np.uint8)
        for text, pill in (('農圓内', '家园中'), ('騎乗申', '骑乘中'), ('出击中', '出战中'), ('冒険', '?'), ('', '')):
            assert kibo_slot_release_status(image, 0, 0, ocr_fn=lambda area, name: [text]) == pill

    @image('kibo/jp_box.webp')
    def test_no_count_outside_release_mode(self, main: UI):
        assert kibo_read_release_count(main.device.image) is None

    @image('kibo/jp_release_mode.webp')
    def test_the_states_are_told_apart(self, main: UI):
        states = {
            'kibo/jp_box.webp': (), 'kibo_grow/box_mutation.webp': (),
            'kibo/jp_release_mode.webp': ('mode',), 'kibo/jp_release_selected.webp': ('mode',),
            'kibo/jp_release_quick.webp': ('card',), 'kibo/jp_release_confirm.webp': ('card', 'page')}
        buttons = {'mode': RELEASE_MODE_CHECK, 'card': BOX_DIALOG_CHECK, 'page': RELEASE_PAGE_CHECK}
        for file, state in states.items():
            main.device.image = image_load(collection(file))
            assert tuple(k for k in ('mode', 'card', 'page') if main.appear(buttons[k])) == state, file
        assert main.appear(RELEASE_PAGE_CANCEL)

    @image('kibo/jp_release_confirm.webp')
    def test_scores_of_the_page(self, main: UI):
        assert release_page_scores(main.device.image) == [3915]

    @image('kibo/jp_release_selected.webp')
    def test_the_kibo_selected_is_on_the_panel(self, main: UI):
        set_game_lang('jp')
        try:
            image = main.device.image
            assert kibo_read_release_count(image) == 1 and kibo_slot_is_selected(image, 3, 3)
            assert kibo_panel_score(image) == kibo_slot_score(image, 3, 3) == 3915
            record = kibo_read_inspector(image, row=3, col=3)
            assert record.level == 1 and record.species_id and not record.unread
        finally:
            set_game_lang('cn')

    def test_a_tap_that_comes_too_late_hits_nothing(self):
        def apart(a, b):
            return a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]

        quick, confirm, reset = (520, 650, 708, 688), (912, 618, 1161, 659), (781, 650, 827, 690)
        bar = (847, 640, 1175, 688)
        assert apart(KIBO_RELEASE_BUTTON.area, quick)
        assert apart(KIBO_RELEASE_CONFIRM.area, confirm)
        cancel = get_button(RELEASE_PAGE_CANCEL).button
        assert all(apart(cancel, other) for other in (confirm, reset, bar))
