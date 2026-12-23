from alasio.testing.screenshot import image

from module.config.config_file import ConfigFile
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
        assert [(r, c) for r, c, pooled in tiles if pooled] == [(0, 0), (0, 2), (0, 3)]
        main.labour_equipped = lambda: set()
        assert main.labour_free(4)[0] == (0, 1)
        assert len(main.labour_free(4)) == 3

    @image('home/labour_element.webp')
    def test_scores(self, main: Home):
        # single scores were missed at their own size, a kibo of a squad with one was never remembered
        rows = [[main.labour_tile_signature(r, c) for c in range(4)] for r in range(2)]
        assert rows == [['41-27-21', '29-29', '27', '25-25-25'], ['29-25', '25', '24', '23']]

    @image('home/labour_element.webp')
    def test_equipped_is_skipped(self, main: Home):
        main.labour_equipped = lambda: set()
        assert (1, 1) in main.labour_free(4, limit=99)
        main.labour_equipped = lambda: {'4:25'}
        free = main.labour_free(4, limit=99)
        assert (1, 1) not in free and (1, 2) in free

    @image('home/labour_wood.webp')
    def test_tags(self, main: Home):
        tiles = main.labour_tiles()
        assert (0, 2) in [t[:2] for t in tiles]
        assert main.labour_tile_busy(0, 2), 'a kibo of a battle squad'

    @image('home/labour_page.webp')
    def test_page(self, main: Home):
        from tasks.base.page import page_home_labour
        assert main.ui_get_current_page() == page_home_labour
        assert main.labour_pool() == (22, 29)
        assert main.labour_counts() == {1: 2, 2: 6, 3: 4, 4: 3, 5: 9, 6: 2, 7: 6, 9: 4, 11: 0}
        # 奇波小屋1号 unfiltered: a kibo of a riding squad and three on the ranch
        assert [main.labour_tile_busy(r, c) for r, c, _ in main.labour_tiles()] == [True, True, True, True]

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
        asked = []

        def busy(row, column):
            asked.append(column)
            return False

        tiles = [(0, 0, True), (0, 1, False), (0, 2, True), (0, 3, False)]
        assert labour_swap(tiles, busy) == ((0, 2), (0, 1))
        # one tag read, not one a tile
        assert asked == [1]
        # busy kibo (ranch, squads) never come in
        tiles = [(0, 0, True), (0, 1, False), (0, 2, True)]
        assert labour_swap(tiles, lambda row, column: True) is None
        # the pooled ones are the best already
        asked.clear()
        assert labour_swap([(0, 0, True), (0, 1, True), (0, 2, False)], busy) is None
        assert labour_swap([(0, 0, False)], busy) is None
        assert asked == []

    @image('home/labour_element.webp')
    def test_swap_element(self, main: Home):
        from tasks.home.labour import labour_swap
        # 元素: tiles 1 (29) and 3 ... the free 29 at (0, 1) ranks above the pooled (0, 2) and (0, 3)
        assert labour_swap(main.labour_tiles(), main.labour_tile_busy) == ((0, 3), (0, 1))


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
        main.labour_tiles = lambda: [(i, 0, k in self.pool) for i, k in enumerate(self.view())]
        main.labour_tile_busy = lambda row, column: False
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
        assert main.labour_tiles()[0] == (0, 0, True)
        assert not main.labour_tile_busy(0, 0)

    @image('home/labour_dialog_riding.webp')
    def test_squad_dialog(self, main: Home):
        # a kibo of the riding squad tapped for the labour: 当前奇波在坐骑编队中，是否确认切换 is never confirmed
        from assets.base.popup.asset import POPUP_CONFIRM
        from tasks.home.labour import OCR_LABOUR_DIALOG, SQUAD_DIALOG_WORDS, labour_dialog_safe
        assert main.appear(POPUP_CONFIRM)
        text = OCR_LABOUR_DIALOG.ocr_dialog(main.device.image)
        assert '是否确认切换' in text and '编队' in text and any(w in text for w in SQUAD_DIALOG_WORDS)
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


class TestUnstaffed:
    """空铁矿场 brought nothing from 12-18 to 12-22: nobody worked there and nothing said so"""
    # NO.1 to NO.31 of that homestead; the scan of 12-22 04:08 ended at NO.24
    LAYOUT = [1000, 13003, 13001, 11001, 10001, 13002, 13004, 2009, 2004, 9001, 3023, 13005, 2007, 2008, 2024, 13011,
              2014, 3023, 2004, 3023, 2008, 1000, 10001, 2007, 2023, 13012, 13013, 2020, 2022, 2021, 2027]

    def test_every_mine_wants_a_kibo(self):
        placed = [HomeBuilding.find(ident) for ident in self.LAYOUT]
        assert labour_demand(placed)[7] == 5
        assert labour_demand(placed[:24])[7] == 3

    def test_drags_start_off_the_chest(self):
        from tasks.home.building import BUILDING_LIST_DRAG
        for forward in (True, False):
            for _ in range(200):
                (x, _), _ = BUILDING_LIST_DRAG.drag_points(forward)
                assert 160 < x < 960

    @image('home/building_mine_idle.webp')
    def test_ribbon(self, main: Home):
        # 工作室 and the shops have a queue that may be empty, the mine has not; NO.26 has its name under a bubble
        from tasks.home.building import OCR_BUILDING_LIST, idle_gatherers
        assert idle_gatherers(OCR_BUILDING_LIST.detect_and_ocr(main.device.image)) == {13013: True}

    @image('home/mine_unstaffed.webp')
    def test_page(self, main: Home):
        from module.base.words import has_word
        from tasks.home.labour import OCR_STATION, STATION_EMPTY
        assert has_word(OCR_STATION.ocr_single_line(main.device.image), STATION_EMPTY)

    @staticmethod
    def watcher(tmp_path, monkeypatch, hour=5):
        """A homestead with 风铜矿场 at NO.6, 工作室 at NO.8 and 空铁矿场 at NO.27, nothing seen today."""
        from datetime import datetime
        from types import SimpleNamespace

        from tasks.home import building, labour
        monkeypatch.setattr(labour, 'ConfigFile', lambda config, name: ConfigFile(config, name, folder=str(tmp_path)))
        monkeypatch.setattr(labour, 'server_now', lambda: datetime(2026, 12, 22, hour))
        main = labour.HomeLabour.__new__(labour.HomeLabour)
        main.config = SimpleNamespace(config_name='watch', is_template_config=False)
        main._building_layout = building.BuildingLayoutRecord.for_config('watch', folder=str(tmp_path))
        main._building_layout.update_slots({6: 13002, 8: 2009, 27: 13013})
        main.device = SimpleNamespace(image=None)
        main.views, main.entered = [], []
        main.building_list_enter = lambda: main.entered.append('list')
        main.building_collect = lambda: None
        main.labour_unstaffed = lambda idle: list(idle)

        def insight(this, find):
            while main.views:
                view = main.views.pop(0)
                monkeypatch.setattr(building, 'idle_gatherers', lambda results, seen=view: seen)
                if find() is not None:
                    return True
            return None

        monkeypatch.setattr(building, 'BUILDING_LIST_DRAG', SimpleNamespace(insight=insight))
        monkeypatch.setattr(building, 'OCR_BUILDING_LIST', SimpleNamespace(detect_and_ocr=lambda image: []))
        return main

    def test_watch_uses_what_the_chores_saw(self, tmp_path, monkeypatch):
        from tasks.home import building
        main = self.watcher(tmp_path, monkeypatch)
        layout = main.building_layout()
        assert layout.gatherers() == [13002, 13013]
        # nothing seen, or only one of the two: wait for the other chores
        assert not main.labour_watch_due()
        layout.note_gatherers({13002: False})
        assert not main.labour_watch_due()
        layout.note_gatherers({13013: True})
        layout.save()
        # the next task reads it from the file
        main._building_layout = building.BuildingLayoutRecord.for_config('watch', folder=str(tmp_path))
        assert main.labour_watch_due()
        assert main.labour_watch() == [HomeBuilding.find(13013)] and not main.entered
        assert not main.labour_watch_due()
        # what was seen yesterday says nothing about today
        monkeypatch.setattr(building, 'server_day', lambda: '2099-01-01')
        assert main.building_layout().gatherers_today() == {}

    def test_watch_looks_itself_from_midday(self, tmp_path, monkeypatch):
        main = self.watcher(tmp_path, monkeypatch, hour=12)
        main.building_layout().note_gatherers({13002: False})
        assert main.labour_watch_due()
        # no further than the last mine, and once
        main.views = [{}, {13002: False}, {13013: True}, {}]
        assert main.labour_watch() == [HomeBuilding.find(13013)]
        assert main.entered == ['list'] and main.views == [{}]
        assert not main.labour_watch_due()

    def test_watch_ends_when_a_mine_cannot_be_read(self, tmp_path, monkeypatch):
        main = self.watcher(tmp_path, monkeypatch, hour=12)
        main.views = [{13002: True}, {}]
        assert main.labour_watch() == [HomeBuilding.find(13002)] and main.entered == ['list']
        assert not main.labour_watch_due()

    def test_watched_once_a_day_whatever_the_pool_says(self, tmp_path, monkeypatch):
        import json

        from tasks.home import labour
        main = self.watcher(tmp_path, monkeypatch, hour=12)
        main.views = [{13002: False, 13013: True}]
        assert main.labour_watch_due()
        labour.save_labour(main.config, {7: 5}, {7: 4})
        assert not main.labour_watch_due()
        monkeypatch.setattr(labour, 'server_day', lambda: '2099-01-01')
        assert main.labour_watch_due()
        assert main.labour_watch() == [HomeBuilding.find(13013)]
        assert not main.labour_watch_due()
        data = json.loads((tmp_path / 'watch.labour.json').read_text(encoding='utf-8'))
        assert data['unstaffed'] == ['空铁矿场'] and data['types']['7'] == {'name': '采矿', 'places': 5, 'pool': 4}
