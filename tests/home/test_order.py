from itertools import chain, repeat

from alasio.testing.screenshot import image

from assets.home.order.asset import ORDER_SUBMIT
from module.base.button import ClickButton
from module.config.config import Config
from tasks.home.home import Home
from tasks.home.ocr import NeedCounter
from tasks.home.order import OCR_ORDER_COIN, OCR_ORDER_COUNT
from tests.sim import SimDevice


def cards(main):
    """(column, order, have, need) of the whole cards in view"""
    return [((x - 502) // 200, order.cn, have, need) for x, y, order, have, need in main.order_cards()]


class TestOrderCards:
    @image('home/order_top.webp')
    def test_top(self, main: Home):
        # the second row is cut under its title, its counters are not read
        assert cards(main) == [
            (0, '浮音风铃委托', 0, 5), (1, '尘石砖供应', 0, 70), (2, '蜜汁征集', 200, 200), (3, '桃荔子征集', 0, 200)]
        order = main.order_cards()[0][2]
        assert order.needs[0][1] == 1200017  # 浮音风铃

    @image('home/order_bottom.webp')
    def test_bottom(self, main: Home):
        # the first row is cut above its titles; "0/7" read as "017" without the tight crop
        assert cards(main) == [
            (0, '苗鸡木雕委托', 0, 7), (1, '尘石砖供应', 0, 70),
            (2, '新鲜的蛋征集', 107, 200), (3, '斑红菇征集', 200, 200)]

    @image('home/order_none.webp')
    def test_none(self, main: Home):
        # the title read as 良神石俑批量委托
        assert cards(main) == [(0, '尘石砖供应', 0, 70), (1, '狼神石俑批量委托', 0, 20), (2, '月麻布订单', 1, 17)]

    @image('home/order_none.webp')
    def test_refresh_icons(self, main: Home):
        # each whole card has its refresh icon 92 px right of and 114 px above its label; 总刷新次数: 6
        from assets.home.order.asset import ORDER_REFRESH
        from tasks.home.order import ORDER_REFRESH_OFFSET
        dx, dy = ORDER_REFRESH_OFFSET
        for x, y, *_ in main.order_cards():
            icons = main.match_multi(ORDER_REFRESH, search=(x + dx - 25, y + dy - 25, x + dx + 25, y + dy + 25))
            assert len(icons) == 1
            cx, cy = icons[0].area[0] + 12, icons[0].area[1] + 12
            assert abs(cx - x - dx) <= 3 and abs(cy - y - dy) <= 3
        assert main.order_refresh_left() == 6

    @image('home/order_ready_counter.webp')
    def test_ready_counter(self, main: Home):
        # "7/7" of a card ready to submit read as "717", the need comes from the order
        assert cards(main) == [
            (0, '浮音风铃委托', 0, 5), (1, '桃荔子征集', 0, 200),
            (2, '苗鸡木雕委托', 7, 7), (3, '狼神石俑批量委托', 0, 20)]


class TestNeedCounter:
    def test_lost_slash(self):
        def read(text, needs):
            have, _, need = NeedCounter((0, 0, 10, 10), needs=needs, name='TEST').format_result(text)
            return have, need

        assert read('717', [7]) == (7, 7)
        assert read('0170', [70]) == (0, 70)
        # the needs of a recipe tell which digits are the needed part
        assert read('643713', [3, 1]) == (6437, 3)
        assert read('6771', [2, 1, 1]) == (67, 1)
        assert read('6437/3', [3, 1]) == (6437, 3)
        assert read('6771', []) == (0, 0)

    def test_slash_read_as_a_letter(self):
        def read(text, needs):
            have, _, need = NeedCounter((0, 0, 10, 10), needs=needs, name='TEST').format_result(text)
            return have, need

        assert read('0i2', [2, 5]) == (0, 2) and read('12|5', [2, 5]) == (12, 5) and read('3l2', [2, 5]) == (3, 2)
        # only for an amount the recipe takes, and with one letter
        assert read('0i3', [2, 5]) == (0, 0) and read('0i2', []) == (0, 0) and read('0ii2', [2, 5]) == (0, 0)


class TestOrderDisambiguation:
    def test_duplicate_name_disambiguation(self):
        from tasks.home.order import disambiguate_order, order_candidates, parse_order_reward

        # 迷你狼神石俑委托: tutorial lv=1 reward=7000 (1000001) vs repeatable lv=3 reward=40000 (1101041)
        wolf = order_candidates('迷你狼神石俑委托')
        assert {o.level for o in wolf} == {1, 3}
        assert disambiguate_order(wolf, need_counts=[7], level=3).id == 1101041
        assert disambiguate_order(wolf, need_counts=[7], level=1).id == 1000001
        assert disambiguate_order(wolf, need_counts=[7], reward=40000).id == 1101041
        assert disambiguate_order(wolf, need_counts=[7], reward=7000).id == 1000001
        assert disambiguate_order(wolf, need_counts=[7]).id == 1101041

        # 烟花工坊大采购: 2-need (20, 67) reward 15000 vs (25, 83) reward 18000
        fw = order_candidates('烟花工坊大采购')
        assert len(fw) == 2
        assert disambiguate_order(fw, need_counts=[20, 67]).reward[0][2] == 15000
        assert disambiguate_order(fw, need_counts=[25, 83]).reward[0][2] == 18000
        assert disambiguate_order(fw, need_counts=[25]).reward[0][2] == 18000
        assert disambiguate_order(fw, reward=15000).needs == (('common_item', 303008, 20), ('common_item', 303005, 67))
        assert disambiguate_order(fw, reward=18000).needs == (('common_item', 303008, 25), ('common_item', 303005, 83))

        # Reward parser handles coin-icon prefix and UP-badge trailing artifacts
        assert parse_order_reward('0X40000', expected=[40000, 7000]) == 40000
        assert parse_order_reward('0X80001', expected=[8000]) == 8000
        assert parse_order_reward('X18000W', expected=[15000, 18000]) == 18000

    def test_multi_need_order_card_reads_both_counters(self, monkeypatch):
        from types import SimpleNamespace
        from tasks.home import order as home_order
        from tasks.home.order import HomeOrder

        ho = HomeOrder.__new__(HomeOrder)
        ho.config = SimpleNamespace(is_template_config=True)
        ho.device = SimpleNamespace(image=None)
        ho.match_multi = lambda asset, search=None: [SimpleNamespace(area=(502, 266, 560, 286))]

        monkeypatch.setattr(home_order.Ocr, 'ocr_single_line', lambda self, img: '烟花工坊大采购')
        monkeypatch.setattr(
            home_order.Ocr, 'detect_and_ocr',
            lambda self, img: [
                SimpleNamespace(ocr_text='10/25', box=(470, 326, 520, 350)),
                SimpleNamespace(ocr_text='30/83', box=(540, 326, 590, 350)),
            ],
        )
        found = ho.order_cards()
        assert len(found) == 1
        _, _, kw, have, need = found[0]
        assert kw.cn == '烟花工坊大采购'
        assert kw.reward[0][2] == 18000
        assert have == (10, 30) and need == (25, 83)


class TestOrderCardsJP:
    @image('home/jp_order_ready.webp')
    def test_ready_counter_of_three_digits(self, main: Home):
        # the JP counter 167/167 is wider than the CN one: the last digit was cut by the region
        from module.base.lang import set_game_lang
        set_game_lang('jp')
        try:
            cards = main.order_cards()
            # 納品: the gold button of every order that can be handed in
            submits = len(main.match_multi(ORDER_SUBMIT, search=(420, 100, 1250, 630)))
        finally:
            set_game_lang('cn')
        assert [(card[2].cn, card[3], card[4]) for card in cards] == [('闪锡海量收购', 167, 167)]
        assert submits == 4

    @image('home/jp_order_ready.webp')
    def test_tier(self, main: Home, monkeypatch):
        from tasks.home import order as home_order
        assert main._read_order_tier(483, 350) == 1
        # OCR gives the 上級 of the JP board (鏡鉄工芸品の特級依頼, 12-20) with the CN 级
        for text, level in (('上级', 3), ('上級', 3), ('中級', 2), ('中级', 2), ('普通', 1), ('高级', 3), ('', 0)):
            monkeypatch.setattr(home_order.Ocr, 'ocr_single_line', lambda self, img, text=text: text)
            assert main._read_order_tier(483, 350) == level, text

    def test_two_orders_of_one_jp_name(self, monkeypatch):
        # 轻羽冠批量委托 (8, 星识 20-29) and 轻羽冠大量委托 (28, 星识 30-44) have one JP name; only the first was a
        # candidate, so the counter of the second was no known need and the card was left out
        from types import SimpleNamespace

        from module.base.lang import set_game_lang
        from tasks.home import order as home_order
        from tasks.home.order import HomeOrder, order_candidates

        ho = HomeOrder.__new__(HomeOrder)
        ho.config = SimpleNamespace(is_template_config=True)
        ho.device = SimpleNamespace(image=None)
        ho.match_multi = lambda asset, search=None: [SimpleNamespace(area=(502, 266, 560, 286))]
        read = {}
        monkeypatch.setattr(home_order.Ocr, 'ocr_single_line', lambda self, img: self.format_result(read[self.name]))
        set_game_lang('jp')
        try:
            for title, few, many in (('軽羽の冠の大量依頼', '轻羽冠批量委托', '轻羽冠大量委托'),
                                     ('宝石箱の大量依頼', '首饰盒批量委托', '首饰盒大量委托'),
                                     ('森鏡の木鼓の大量依頼', '森镜木鼓批量委托', '森镜木鼓大量委托')):
                assert {o.cn for o in order_candidates(title)} == {few, many}
                for name in (few, many):
                    need = needed_by(name)
                    read.update(OCR_ORDER_TITLE=title, OCR_ORDER_COUNTER=f'3/{need}')
                    assert [(c[2].cn, c[3], c[4]) for c in ho.order_cards()] == [(name, 3, need)]
        finally:
            set_game_lang('cn')
        # the CN names differ, one stays one
        assert {o.cn for o in order_candidates('轻羽冠大量委托')} == {'轻羽冠大量委托'}


def needed_by(cn):
    from tasks.home.keywords import HomeOrder as OrderKeyword
    return next(o.needs[0][2] for o in OrderKeyword.instances.values() if o.cn == cn)


class SimBoard(SimDevice):
    """A board of `count` orders, the first card goes away a few frames after its submit is clicked"""

    def __init__(self, clock, count=9, fade=3):
        self.count = count
        self.fade = fade
        self.clicked = None
        super().__init__(clock)

    def on_click(self, button):
        self.clicked = 0

    def click_record_clear(self):
        pass

    def screenshot(self):
        if self.clicked is not None:
            self.clicked += 1
            if self.clicked == self.fade:
                self.count -= 1
        return super().screenshot()


class ReadHome(Home):
    def on_page(self, page):
        return True

    def is_order_submit_at(self, button):
        return self.device.clicked is None or self.device.clicked < self.device.fade


class BoardHome(ReadHome):
    # the coins of the board read as 1 (live 2026-12-18 to 12-21), the count still reads
    def get_order_coin(self, record=True):
        return 1

    def order_count(self):
        return self.device.count


class TestOrderSubmit:
    def test_count_confirms(self, clock):
        device = SimBoard(clock)
        main = BoardHome(Config('template'), device=device)
        assert main.order_submit_one(ClickButton((1108, 569, 1170, 589), name='SUBMIT'))
        assert device.count == 8

    def test_last_order(self, clock, monkeypatch):
        # live 2026-12-23 13:15:47: the board went from 1/15 to 0/15 while the coins stayed at 1m, the order was taken
        # for not submitted after 12 s
        device = SimBoard(clock, count=1)
        monkeypatch.setattr(OCR_ORDER_COIN, 'ocr_single_line', lambda _: 1000000)
        monkeypatch.setattr(OCR_ORDER_COUNT, 'ocr_single_line', lambda _: (device.count, 15 - device.count, 15))
        main = ReadHome(Config('template'), device=device)
        start = clock.perf_counter()
        assert main.order_submit_one(ClickButton((503, 382, 565, 402), name='SUBMIT'))
        assert device.count == 0
        assert clock.perf_counter() - start < 5

    def test_count_unread(self, clock, monkeypatch):
        # a counter that is not read is no board without orders
        device = SimBoard(clock, fade=999)
        counts = chain([(1, 14, 15)], repeat((0, 0, 0)))
        monkeypatch.setattr(OCR_ORDER_COIN, 'ocr_single_line', lambda _: 1000000)
        monkeypatch.setattr(OCR_ORDER_COUNT, 'ocr_single_line', lambda _: next(counts))
        main = ReadHome(Config('template'), device=device)
        assert not main.order_submit_one(ClickButton((503, 382, 565, 402), name='SUBMIT'))

    def test_nothing_left(self, clock):
        # a button fading out with its card: the board keeps its count, no order counted
        device = SimBoard(clock, fade=999)
        main = BoardHome(Config('template'), device=device)
        assert not main.order_submit_one(ClickButton((1108, 569, 1170, 589), name='SUBMIT'))


class TestOrderBoard1221:
    # live 2026-12-21: 镜铁 read as 竞铁 matched 空铁工艺特级委托, the two counters of 烟花工坊大采购 read as one text
    @image('home/order_board_1221.webp')
    def test_top(self, main: Home):
        assert [(x, o.cn, h, n) for x, y, o, h, n in main.order_cards()] == [
            (502, '烟花工坊大采购', (8, 11), (25, 83)), (704, '镜铁工艺特级委托', 1, 60),
            (905, '烟花工坊大采购', (8, 11), (25, 83)), (1107, '镜铁工艺特级委托', 1, 60)]
        assert main.order_count() == 9
        assert main.get_order_coin(record=False) == 904482

    @image('home/order_board_1221_drag.webp')
    def test_second_row(self, main: Home):
        assert [o.cn for x, y, o, h, n in main.order_cards()] == [
            '云棉布海量供应', '镜铁工艺特级委托', '石矿特级委托', '硬木板海量供应']


def test_split_counters():
    from tasks.home.order import split_counters
    assert split_counters('8/2511/83', [[20, 25], [67, 83]]) == ['8/25', '11/83']
    assert split_counters('8/25', [[20, 25]]) == ['8/25']
    # a part that is no known need is left alone
    assert split_counters('8/3011/83', [[20, 25], [67, 83]]) == ['8/3011/83']


class SimRefused(SimDevice):
    """A submit the trading post refuses: 交易站操作错误 (12-22 00:51 stuck frame) until its X"""

    def __init__(self, clock):
        from alasio.base.image.imfile import image_load
        from tests.home.test_sale import collection
        self.error = image_load(collection('home/order_trade_error.webp'))
        self.state = 'board'
        super().__init__(clock)

    def render(self):
        return self.error if self.state == 'error' else super().render()

    def on_click(self, button):
        if button.name == 'SUBMIT':
            self.state = 'error'
        elif button.name == 'POPUP_CLOSE':
            self.state = 'board'

    def click_record_clear(self):
        pass


class RefusedHome(BoardHome):
    def order_count(self):
        return 9

    def on_page(self, page):
        if self.device.state == 'board':
            return True
        self.ui_additional()
        return False

    def is_order_submit_at(self, button):
        return True


class TestOrderRefused:
    def test_refused_submit(self, clock):
        # 12-22 00:52: the message had no handler, HomeProduce waited under it until GameStuckError
        device = SimRefused(clock)
        main = RefusedHome(Config('template'), device=device)
        assert main.order_submit_one(ClickButton((1108, 382, 1170, 402), name='SUBMIT')) is None
        assert [str(b) for b in device.clicks] == ['SUBMIT', 'POPUP_CLOSE']
        assert device.state == 'board'

    def test_refused_card_is_not_tapped_again(self, clock, monkeypatch):
        # the refused card stays on the board with its gold button: tapped again, it was refused again, forever
        from tasks.home import order as order_module
        main = Home(Config('template', task='Home'), device=SimDevice(clock))
        first = ClickButton((704, 382, 766, 402), name='ORDER_SUBMIT_1')
        second = ClickButton((1108, 382, 1170, 402), name='ORDER_SUBMIT_2')
        board = [first, second]
        taps = []

        def submit(button):
            taps.append(button)
            if button is first:
                return None
            board.remove(button)
            return True

        monkeypatch.setattr(order_module.OCR_ORDER_COUNT, 'ocr_single_line', lambda image: (9, 6, 15))
        monkeypatch.setattr(order_module, 'home_coin_guide', lambda config: False)
        main.ui_ensure = lambda page: None
        main.get_order_coin = lambda record=True: 1
        main.order_top = lambda: None
        main.on_page = lambda page: True
        main.iter_order_submit = lambda guide=False: list(board)
        main.order_submit_one = submit
        main.order_drag = lambda: False
        monkeypatch.setattr(type(main.config.HomeOrderWeek), 'update', lambda self: None)
        assert main.order_submit_all() == 1
        assert taps == [first, second]
