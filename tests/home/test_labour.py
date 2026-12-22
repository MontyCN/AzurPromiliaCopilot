from alasio.testing.screenshot import image

from tasks.home.home import Home
from tasks.home.keywords import HomeBuilding
from tasks.home.labour import labour_demand, labour_next

ACCOUNT = ['工作台', '星辉矿场', '林果园', '共鸣石台', '烹饪锅', '风铜矿场', '熔炉', '元素石炉', '元素祭坛', '炼金台',
           '孵化桩', '投食点', '制革台', '纺车', '耕作小屋']


def buildings(names):
    return [next(b for b in HomeBuilding.instances.values() if b.cn == n) for n in names]


class TestPlan:
    def test_demand(self):
        demand = labour_demand(buildings(ACCOUNT))
        # 燃火 熔炉 烹饪锅, 手工 制革台 纺车 (工作台 excluded as zero-requirement station), 伐木 林果园,
        # 元素 石炉 炼金 共鸣 祭坛, the farm 2 耕作 + 1 浇水, 采矿 two mines, 照料 孵化桩 投食点
        assert demand == {1: 2, 2: 2, 3: 1, 4: 4, 5: 2, 6: 1, 7: 2, 9: 2}
        # the farm is not in the building list, it is there anyway
        assert labour_demand(buildings([n for n in ACCOUNT if n != '耕作小屋'])) == demand

    def test_demand_multi_copy_and_skip_zero_req_stations(self):
        # 3x 孵化桩 + 投食点 -> 4 照料; 2x 熔炉 + 2x 烹饪锅 -> 4 燃火; 2x 纺车 + 制革台 -> 3 手工;
        # duplicate 工作台 and 磨坊 add 0 mandatory 手工 places
        multi = buildings([
            '工作台', '工作台', '磨坊', '孵化桩', '孵化桩', '孵化桩', '投食点',
            '熔炉', '熔炉', '烹饪锅', '烹饪锅', '纺车', '纺车', '制革台',
        ])
        demand = labour_demand(multi)
        assert demand[9] == 4
        assert demand[1] == 4
        assert demand[2] == 3
        assert demand[5] == 2 and demand[6] == 1

    def test_next(self):
        demand = {1: 2, 2: 3, 3: 1, 4: 4, 5: 2, 6: 1, 7: 2, 9: 2}
        # the NUM column of the capture: 元素 3 for 4 places is the only type short
        counts = {1: 2, 2: 6, 3: 4, 4: 3, 5: 9, 6: 2, 7: 6, 9: 4, 11: 0}
        assert labour_next(demand, counts) == 4
        # every type covered: fewest spare kibo for its places, then essential priority (燃火 before 元素)
        assert labour_next(demand, {**counts, 4: 4}) == 1
        assert labour_next(demand, {**counts, 4: 5}) == 1
        assert labour_next({}, counts) is None


class TestPage:
    @image('home/labour_element.webp')
    def test_element(self, main: Home):
        assert main.labour_pool() == (22, 29)
        tiles = main.labour_tiles()
        assert len(tiles) == 13
        # the best three of 元素 are in the pool already (冰灵偶 27 added by hand), the first free one is next
        assert [(r, c) for r, c, pooled, busy in tiles if pooled] == [(0, 0), (0, 2), (0, 3)]
        assert [(r, c) for r, c, pooled, busy in tiles if not pooled and not busy][0] == (0, 1)

    @image('home/labour_wood.webp')
    def test_tags(self, main: Home):
        tiles = main.labour_tiles()
        busy = [(r, c) for r, c, pooled, b in tiles if b]
        assert (0, 2) in busy, 'a kibo of a battle squad'

    @image('home/labour_page.webp')
    def test_page(self, main: Home):
        from tasks.base.page import page_home_labour
        assert main.ui_get_current_page() == page_home_labour
        assert main.labour_pool() == (22, 29)
        assert main.labour_counts() == {1: 2, 2: 6, 3: 4, 4: 3, 5: 9, 6: 2, 7: 6, 9: 4, 11: 0}
        # 奇波小屋1号 unfiltered: a kibo of a riding squad and three on the ranch
        assert [busy for r, c, pooled, busy in main.labour_tiles()] == [True, True, True, True]

    @image('home/labour_filter_popup.webp')
    def test_filter_popup(self, main: Home):
        from assets.home.labour.asset import LABOUR_FILTER_CHECK
        from tasks.home.labour import OCR_FILTER_COUNT
        assert main.appear(LABOUR_FILTER_CHECK)
        assert OCR_FILTER_COUNT.ocr_single_line(main.device.image)[0::2] == (0, 9)

    @image('home/labour_filter_popup.webp')
    def test_filter_left_open(self, main: Home):
        # an interrupted run left the popup open: it is closed with its own X before anything else
        assert main.ui_additional()
        assert [str(c) for c in main.device.clicks] == ['LABOUR_FILTER_CLOSE']


class TestSwap:
    def test_swap(self):
        from tasks.home.labour import labour_swap
        # best first: a free kibo above the last pooled one swaps with it
        tiles = [(0, 0, True, False), (0, 1, False, False), (0, 2, True, False), (0, 3, False, False)]
        assert labour_swap(tiles) == ((0, 2), (0, 1))
        # busy kibo (ranch, squads) never come in
        tiles = [(0, 0, True, False), (0, 1, False, True), (0, 2, True, False)]
        assert labour_swap(tiles) is None
        # the pooled ones are the best already
        assert labour_swap([(0, 0, True, False), (0, 1, True, False), (0, 2, False, False)]) is None
        assert labour_swap([(0, 0, False, False)]) is None

    @image('home/labour_element.webp')
    def test_swap_element(self, main: Home):
        from tasks.home.labour import labour_swap
        # 元素: tiles 1 (29) and 3 ... the free 29 at (0, 1) ranks above the pooled (0, 2) and (0, 3)
        assert labour_swap(main.labour_tiles()) == ((0, 3), (0, 1))


class SimPool:
    """
    A full pool: `pool` and `free` are kibo by name with their work types, best first; a tile of the filtered grid is
    a kibo of the type.
    """

    def __init__(self, pool, free, refused=()):
        self.kibo = {**pool, **free}
        self.pool = set(pool)
        self.refused = set(refused)
        self.shown = None
        self.taps = []

    def make(self):
        main = Home.__new__(Home)
        main.labour_filter = lambda labor: setattr(self, 'shown', labor)
        main.labour_filter_clear = lambda: setattr(self, 'shown', None)
        main.labour_counts = lambda: {
            t: sum(t in self.kibo[k] for k in self.pool) for t in (1, 2, 3, 4, 5, 6, 7, 9, 11)}
        main.labour_tiles = lambda: [(i, 0, k in self.pool, False) for i, k in enumerate(self.view())]
        main.labour_free = lambda labor: [(i, 0) for i, k in enumerate(self.view()) if k not in self.pool]
        main.labour_tile_tap = self.tap
        main.labour_pool = lambda: (len(self.pool), 32)
        main.labour_add = self.add
        return main

    def view(self):
        return [k for k, types in self.kibo.items() if self.shown in types]

    def tap(self, tile, change, name):
        kibo = self.view()[tile[0]]
        self.taps.append((kibo, change))
        if change > 0 and kibo in self.refused:
            return False
        (self.pool.add if change > 0 else self.pool.discard)(kibo)
        return True

    def add(self, labor):
        self.shown = labor
        done = any(self.tap((i, 0), 1, '') for i, k in enumerate(self.view()) if k not in self.pool)
        self.shown = None
        return done


class TestBalance:
    # 采矿 7 with 5 mines, 耕作 with 2 places
    POOL = {'m1': (7,), 'm2': (7,), 'm3': (7,), 'm4': (7,), 'f1': (5,), 'f2': (5,), 'f3': (5,), 'f4': (5, 7)}

    def test_move(self):
        from tasks.home.labour import labour_move
        assert labour_move({7: 5, 5: 2}, {7: 4, 5: 8, 6: 6}) == (7, [5])
        # enough everywhere, or nothing to give (浇水 is never given)
        assert labour_move({7: 4, 5: 2}, {7: 4, 5: 8}) is None
        assert labour_move({7: 5, 5: 8}, {7: 4, 5: 8, 6: 6}) is None
        assert labour_move({7: 5, 5: 2}, {7: 4, 5: 8}, tried={7}) is None

    def test_mine_gets_a_worker(self):
        # f4 mines too: it stays, the next one goes
        sim = SimPool(self.POOL, {'new': (7,)})
        assert sim.make().labour_balance({7: 6, 5: 2}) == 1
        assert sim.pool == {'m1', 'm2', 'm3', 'm4', 'f1', 'f2', 'f4', 'new'}

    def test_refused_kibo_leaves_the_pool_as_it_was(self):
        sim = SimPool(self.POOL, {'squad': (7,)}, refused={'squad'})
        assert sim.make().labour_balance({7: 6, 5: 2}) == 0
        assert sim.pool == set(self.POOL)

    def test_failed_put_back(self, monkeypatch):
        # the kibo taken out does not go back: another one of its type takes the place, never an empty one in silence
        sim = SimPool({**self.POOL, 'f3': (5,)}, {'squad': (7,), 'f9': (5,)}, refused={'squad', 'f3'})
        assert sim.make().labour_balance({7: 6, 5: 2}) == 0
        assert sim.pool == set(self.POOL) - {'f3'} | {'f9'}
        # a kibo needed for another type does not go back either (f4 mines too)
        sim = SimPool(self.POOL, {'new': (7,)}, refused={'f4', 'new'})
        warnings = []
        monkeypatch.setattr('tasks.home.labour.logger.warning', warnings.append)
        sim.make().labour_balance({7: 6, 5: 2})
        assert len(sim.pool) == len(self.POOL) - 1
        assert any('stays empty' in w for w in warnings)

    def test_no_free_kibo_takes_nobody_out(self):
        sim = SimPool(self.POOL, {})
        assert sim.make().labour_balance({7: 6, 5: 2}) == 0
        assert sim.taps == []


class TestDialog:
    def test_unknown_is_cancelled(self):
        from tasks.home.labour import labour_dialog_safe
        # nothing is confirmed until a dialog is captured and understood
        assert not labour_dialog_safe('该奇波正在骑乘小队中，是否移出？')
        assert not labour_dialog_safe('')

    @image('home/labour_crowns.webp')
    def test_crowns_are_variants(self, main: Home):
        # a crown marks a 星彩 / 闪光 kibo (星彩浮云), not a squad: such kibo work like the others; a kibo of a squad
        # is refused by its confirm dialog, which is always cancelled
        tiles = {(r, c): (pooled, busy) for r, c, pooled, busy in main.labour_tiles()}
        assert tiles[(0, 0)] == (True, False)

    @image('home/labour_dialog_riding.webp')
    def test_squad_dialog(self, main: Home):
        # a kibo of the riding squad tapped for the labour: 当前奇波在坐骑编队中，是否确认切换 is never confirmed
        from assets.base.popup.asset import POPUP_CONFIRM
        from tasks.home.labour import OCR_LABOUR_DIALOG, SQUAD_DIALOG_WORDS, labour_dialog_safe
        assert main.appear(POPUP_CONFIRM)
        text = OCR_LABOUR_DIALOG.ocr_single_line(main.device.image)
        assert '编队' in text and any(w in text for w in SQUAD_DIALOG_WORDS)
        assert not labour_dialog_safe(text)


class TestWordsJP:
    def test_dialogs(self):
        from module.base.words import has_any_word
        from tasks.home.labour import SQUAD_DIALOG_WORDS, labour_dialog_safe
        for text in ('このキボは戦闘編成に含まれています。切り替えますか?',
                     'このキボはマウント編成に含まれています。切り替えますか?',
                     'キボは装備中です。派遣してもよろしいですか?'):
            assert has_any_word(text, *SQUAD_DIALOG_WORDS)
            assert not labour_dialog_safe(text)

    def test_tags(self):
        from tasks.home.labour import labour_tag_busy
        assert all(labour_tag_busy(t) for t in ('騎乗チーム', '謎解きチーム', '戦闘チーム', '骑乘小队', '放牧中'))
        assert not any(labour_tag_busy(t) for t in ('', '30', '派遣中'))


class TestFilterJP:
    @image('home/jp_labour_filter.webp')
    def test_filter_popup(self, main: Home):
        from assets.home.labour.asset import LABOUR_FILTER_CHECK, LABOUR_FILTER_CONFIRM
        from module.base.lang import set_game_lang
        set_game_lang('jp')
        try:
            assert main.appear(LABOUR_FILTER_CHECK) is True
            assert main.appear(LABOUR_FILTER_CONFIRM) is True
        finally:
            set_game_lang('cn')

    @image('home/jp_labour_filtered.webp')
    def test_filtered_grid(self, main: Home):
        from assets.home.labour.asset import LABOUR_FILTERED
        from module.base.lang import set_game_lang
        set_game_lang('jp')
        try:
            assert main.appear(LABOUR_FILTERED) is True
        finally:
            set_game_lang('cn')
