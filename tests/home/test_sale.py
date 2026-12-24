import os
from datetime import datetime, timedelta, timezone

import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from assets.base.popup.asset import POPUP_CONFIRM
from assets.home.farm.asset import AUTO_SEED, AUTO_SEED_ON, HIGH_STAR_SEED, HIGH_STAR_SEED_ON
from assets.home.hub.asset import HOME_GOTO_SALE
from assets.home.sale.asset import (
    SALE_CHECK, SALE_CONFIRM, SALE_MAX_MODE, SALE_REPORT_CLOSE, SALE_SORT_OFF, SALE_TITLE)
from module.base.button import ClickButton, get_button
from module.base.lang import set_game_lang
from module.config.config import Config
from tasks.base.page import page_home
from tasks.home.base import coin_plausible
from tasks.home.home import Home
from tasks.home.keywords import HomeOrder, HomeSellPrice
from tasks.home.order import OCR_ORDER_COIN
from tasks.home.sale import (OCR_SALE_DIALOG, sale_dialog_known,
    OCR_SALE_INCOME, OCR_SALE_STOCK, order_goods, sale_boosted_price, sale_name, sale_offers, sale_week)
from tests.jp_util import jp_only
from tests.sim import SimDevice


def collection(name):
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(root, 'collection', name)


class SaleSim(SimDevice):
    """The hub, a tap on 货品出售, its page for a moment, then the 财报 of the day over it until its X"""
    frames = {
        'hub': 'home/hub.webp',
        'page': 'home/sale_empty.webp',
        'report': 'home/sale_report_left_open.webp',
    }

    def __init__(self, clock=None):
        self.state = 'hub'
        self.shots = 0
        self.images = {k: image_load(collection(v)) for k, v in self.frames.items()}
        super().__init__(clock)

    def render(self):
        if self.state == 'page' and self.shots == 2:
            self.state = 'report'
        return self.images[self.state]

    def screenshot(self):
        self.shots += 1
        return super().screenshot()

    def on_click(self, button):
        if button.name == 'HOME_GOTO_SALE':
            self.state, self.shots = 'page', 0
        elif button.name == 'SALE_REPORT_CLOSE':
            self.state, self.shots = 'page', 3


@pytest.fixture
def jp():
    set_game_lang('jp')
    yield
    set_game_lang('cn')


class TestSaleCN:
    @image('home/sale_report.webp')
    def test_report_covers_the_page(self, main: Home):
        assert main.appear(SALE_REPORT_CLOSE) is True
        assert main.is_in_sale() is False

    @image('home/sale_report_left_open.webp')
    def test_report_left_open_is_closed_from_any_page(self, main: Home, monkeypatch):
        # 12-21 05:00 stuck frame: Home took the page before the report came over it and left it open, HomeCook's
        # ui_ensure found no page. Its round X is closed like the X of a page now.
        assert main.appear(SALE_REPORT_CLOSE) is True
        clicks = []
        monkeypatch.setattr(main.device, 'click', lambda button: clicks.append(str(button)))
        frames = iter([main.device.image, image_load(collection('home/hub.webp'))])
        monkeypatch.setattr(main.device, 'screenshot', lambda: main.device.set_image(next(frames)) or main.device.image)
        assert main.ui_get_current_page(skip_first_screenshot=False) == page_home
        assert clicks == ['SALE_REPORT_CLOSE']

    def test_report_after_the_page(self, clock):
        # The page shows a moment before the report slides over it: sale_open() takes the page once it stayed
        device = SaleSim(clock)
        main = Home(Config('template', task='Home'), device=device)
        main.ui_ensure = lambda page: None
        assert main.sale_open() is True
        assert [str(b) for b in device.clicks] == ['HOME_GOTO_SALE', 'SALE_REPORT_CLOSE']
        assert device.state == 'page'

    @image('home/sale_empty.webp')
    def test_page(self, main: Home):
        assert main.is_in_sale() is True
        assert main.appear(SALE_REPORT_CLOSE) is False
        assert main.appear(SALE_MAX_MODE) is True
        assert main.appear(SALE_SORT_OFF) is True
        assert main.appear(SALE_CONFIRM) is True
        assert sale_week(main.device.image) == 0
        assert OCR_SALE_INCOME.ocr_single_line(main.device.image) == 0

    @image('home/scene_leave_dialog.webp')
    def test_dialog_text(self, main: Home):
        # one short line in the middle of the dialog, as 是否确认出售选中的货品. Read as a single line of the whole area
        # 是否 came out as 是百 and the sale was cancelled (12-22)
        text = OCR_SALE_DIALOG.ocr_dialog(main.device.image)
        assert text.startswith('是否要离开家园') and not sale_dialog_known(text)
        assert sale_dialog_known('是否确认出售选中的货品？')
        assert sale_dialog_known('選択した商品を売却しますか？')
        # Raw materials in the cart: not what this sells, cancelled in both languages
        assert not sale_dialog_known('确定售卖基础素材么，加工后产品会获得更多收益')
        assert not sale_dialog_known('基本素材を売却しますか？加工後の製品はより高い利益を得られます。')

    @image('home/sale_dialog.webp')
    def test_sale_dialog(self, main: Home):
        # live 12-22, the dialog the first sale was confirmed on
        assert main.appear(POPUP_CONFIRM) is True
        assert sale_dialog_known(OCR_SALE_DIALOG.ocr_dialog(main.device.image))

    @image('home/sale_million.webp')
    def test_after_the_sale(self, main: Home):
        # 806482 + 316980 coins are shown as 1m at the place the order board has them too, Digit read 1
        assert sale_week(main.device.image) == 316980
        assert OCR_ORDER_COIN.ocr_single_line(main.device.image) == 1_000_000

    @image('home/fruit_clear_dialog.webp')
    def test_dialog_lines(self, main: Home):
        text = OCR_SALE_DIALOG.ocr_dialog(main.device.image)
        assert text.startswith('是否确认铲除') and text.endswith('播种')

    @image('home/farm_auto_seed.webp')
    def test_farm_auto_seed_on(self, main: Home):
        assert main.appear(AUTO_SEED) is True
        assert main.appear(AUTO_SEED_ON) is True

    @image('home/seed_high_star_off.webp')
    def test_seed_high_star_off(self, main: Home):
        assert main.appear(HIGH_STAR_SEED) is True
        assert main.appear(HIGH_STAR_SEED_ON) is False
        # the tick box right of the label, the same place on both servers
        assert get_button(HIGH_STAR_SEED).button == (1140, 510, 1172, 542)


@pytest.mark.usefixtures('jp')
class TestSaleJP:
    @image('home/jp_hub_sale.webp')
    def test_hub_entry(self, main: Home):
        assert jp_only(main, HOME_GOTO_SALE)

    @image('home/jp_sale_report.webp')
    def test_report_covers_the_page(self, main: Home):
        assert main.appear(SALE_REPORT_CLOSE) is True
        assert main.is_in_sale() is False

    @image('home/jp_sale_empty.webp')
    def test_page(self, main: Home):
        assert jp_only(main, SALE_CHECK, SALE_TITLE, SALE_MAX_MODE, SALE_SORT_OFF, SALE_CONFIRM)
        assert sale_week(main.device.image) == 0
        assert OCR_SALE_INCOME.ocr_single_line(main.device.image) == 0

    @image('home/jp_sale_sorted.webp')
    def test_sorted(self, main: Home):
        assert main.is_in_sale() is True
        assert main.appear(SALE_SORT_OFF) is False

    @image('home/jp_sale_cart.webp')
    def test_cart(self, main: Home):
        # 普通のポポクッキー（小） x345 at 18; the empty-cart hint stays while the cart holds something
        assert OCR_SALE_INCOME.ocr_single_line(main.device.image) == 6210
        assert sale_week(main.device.image) == 0

    @image('home/jp_sale_sorted.webp')
    def test_offers_read_jp_names(self, main: Home, monkeypatch):
        # 普通のペペパウダー x384, 54 boosted to 73 on the card, OCR reads it 普通のペペバウダー.
        # Not a guide good: offered as one to test the card parser
        price = HomeSellPrice.find('普通のペペパウダー')
        monkeypatch.setattr('tasks.home.sale.guide_sale_prices',
                            lambda: {sale_name(name): price for name in price.normalized.values()})
        assert sale_boosted_price(price.price) == 73
        offers = sale_offers(OCR_SALE_STOCK.detect_and_ocr(main.device.image), 10_000_000)
        assert [(o.name, o.count, o.unit_price) for o in offers] == [('普通派派粉', 384, 73)]
        # nothing fits under the weekly cap that is left
        assert sale_offers(OCR_SALE_STOCK.detect_and_ocr(main.device.image), 73 * 384 - 1) == []

    @image('home/jp_farm_auto_seed.webp')
    def test_farm_auto_seed_on(self, main: Home):
        assert jp_only(main, AUTO_SEED, AUTO_SEED_ON)

    @image('home/jp_farm_auto_seed_off.webp')
    def test_farm_auto_seed_off(self, main: Home):
        assert main.appear(AUTO_SEED) is True
        assert main.appear(AUTO_SEED_ON) is False
        # the 开启 half of the JP switch, right of the longer label
        assert get_button(AUTO_SEED).button == (427, 583, 478, 602)

    @image('home/jp_seed_high_star_off.webp')
    def test_seed_high_star_off(self, main: Home):
        assert jp_only(main, HIGH_STAR_SEED)
        assert main.appear(HIGH_STAR_SEED_ON) is False

    @image('home/jp_seed_high_star_on.webp')
    def test_seed_high_star_on(self, main: Home):
        assert main.appear(HIGH_STAR_SEED) is True
        assert main.appear(HIGH_STAR_SEED_ON) is True


def test_no_goods_ends_after_the_view_cap(monkeypatch):
    # PR #63: nothing to sell reads GUIDE_SALE_VIEWS views (GUIDE_SALE_VIEWS - 1 drags), closes and returns 0
    from types import SimpleNamespace

    from tasks.home import sale

    main = sale.HomeSale.__new__(sale.HomeSale)
    drags = []
    main.device = SimpleNamespace(image=None, drag=lambda *a, **kw: drags.append(kw.get('name')),
                                  screenshot=lambda: None)
    monkeypatch.setattr(sale.HomeSale, 'sale_open', lambda self: True)
    monkeypatch.setattr(sale.HomeSale, 'sale_used', lambda self, skip_first=True, expected=None: 0)
    monkeypatch.setattr(sale.HomeSale, 'is_in_sale', lambda self: True)
    monkeypatch.setattr(sale.HomeSale, 'sale_sort_by_boost', lambda self: False)
    monkeypatch.setattr(sale.HomeSale, 'appear', lambda self, button, *a, **kw: button is sale.SALE_MAX_MODE)
    monkeypatch.setattr(sale.HomeSale, 'wait_until_stable', lambda self, button: None)
    monkeypatch.setattr(sale.HomeSale, 'ui_page_appear', lambda self, page: True)
    monkeypatch.setattr(sale.HomeSale, 'loop', lambda self, **kw: iter([None]))
    monkeypatch.setattr(sale.OCR_SALE_INCOME, 'ocr_single_line', lambda image: 0)
    monkeypatch.setattr(sale.OCR_SALE_STOCK, 'detect_and_ocr', lambda image: [])
    assert main.sell_guide_goods() == 0
    assert drags == ['HOME_SALE_DRAG'] * (sale.GUIDE_SALE_VIEWS - 1)


def test_sell_only_goods():
    from tasks.home.sale import sale_goods, sell_only_prices
    names = {price.cn for price in sell_only_prices().values()}
    assert '耀目的金麦' in names and '耀目的金沙南瓜' in names
    # no food, flour or handicraft is only for sale
    assert not any(not name.startswith('耀目的') for name in names)
    goods = sale_goods(guide=False, surplus=True)
    assert goods and all(base_ok for _, base_ok in goods.values())
    assert sale_goods(guide=False, surplus=False) == {}


def test_offers_base_price(monkeypatch):
    # a sell-only good takes its base price as well as the boosted one, a guide good only the boosted one
    from types import SimpleNamespace
    price = HomeSellPrice.find('耀目的金麦')

    def rows(unit):
        return [SimpleNamespace(box=(440, 180, 600, 200), ocr_text='耀目的金麦数量12'),
                SimpleNamespace(box=(440, 210, 500, 228), ocr_text=str(unit))]

    goods = {sale_name(price.cn): (price, True)}
    assert [(o.count, o.unit_price) for o in sale_offers(rows(700), 10_000_000, goods)] == [(12, 700)]
    assert [(o.count, o.unit_price) for o in sale_offers(rows(945), 10_000_000, goods)] == [(12, 945)]
    goods = {sale_name(price.cn): (price, False)}
    assert sale_offers(rows(700), 10_000_000, goods) == []


class TestOrderGoods:
    """v0.4.11 read a field the orders did not have: the scheduler stopped at the first sale of a known 星识等级"""

    @pytest.mark.parametrize('level', range(0, 81, 5))
    def test_every_level(self, level):
        assert all(amount > 0 for amount in order_goods(level).values())

    def test_level_picks_the_orders(self):
        # 高级 orders for 星识 45 and up are not on the board at 20
        assert set(order_goods(20)) < set(order_goods(0))
        assert order_goods(55) and order_goods(55) != order_goods(20)

    def test_orders_have_their_levels(self):
        for order in HomeOrder.instances.values():
            assert order.player_levels == () or len(order.player_levels) == 2 and \
                order.player_levels[0] <= order.player_levels[1], order


@pytest.mark.parametrize('level', [0, 20, 55])
def test_a_sale_from_start_to_end(monkeypatch, level):
    # the whole sale at a known 星识等级: a good no order asks for is sold, a small stack of an order good stays
    from types import SimpleNamespace

    import tasks.home.sale as sale
    guide = {price.item[:2]: price for price in sale.guide_sale_prices().values()}
    wanted = order_goods(level)
    ordered = next(price for item, price in guide.items() if order_goods(55).get(item))
    free = next(price for item, price in guide.items() if item not in order_goods(0))
    stock = {free: 3, ordered: 1}
    kept = sale.SALE_ORDER_KEEP * wanted.get(ordered.item[:2], 0) > 1
    assert kept or level == 20

    def rows(image):
        out = []
        for y, (price, count) in zip((180, 280), stock.items()):
            out.append(SimpleNamespace(box=(440, y, 600, y + 20), ocr_text=f'{price.cn}数量{count}'))
            out.append(SimpleNamespace(box=(440, y + 30, 500, y + 48),
                                       ocr_text=str(sale.sale_boosted_price(price.price))))
        return out

    def sale_one(self, offer, used):
        assert offer.count == stock.pop(HomeSellPrice.find(offer.name))
        return True

    main = sale.HomeSale.__new__(sale.HomeSale)
    main.config = SimpleNamespace()
    main.device = SimpleNamespace(image=None, drag=lambda *a, **kw: None, screenshot=lambda: None)
    monkeypatch.setattr(sale, 'known_player_level', lambda config, default=999: level)
    monkeypatch.setattr(sale.HomeSale, 'sale_open', lambda self: True)
    monkeypatch.setattr(sale.HomeSale, 'sale_used', lambda self, skip_first=True, expected=None: 0)
    monkeypatch.setattr(sale.HomeSale, 'is_in_sale', lambda self: True)
    monkeypatch.setattr(sale.HomeSale, 'sale_sort_by_boost', lambda self: False)
    monkeypatch.setattr(sale.HomeSale, 'sale_one', sale_one)
    monkeypatch.setattr(sale.HomeSale, 'appear', lambda self, button, *a, **kw: button is sale.SALE_MAX_MODE)
    monkeypatch.setattr(sale.HomeSale, 'wait_until_stable', lambda self, button: None)
    monkeypatch.setattr(sale.HomeSale, 'ui_page_appear', lambda self, page: True)
    monkeypatch.setattr(sale.HomeSale, 'loop', lambda self, **kw: iter([None]))
    monkeypatch.setattr(sale.OCR_SALE_INCOME, 'ocr_single_line', lambda image: 0)
    monkeypatch.setattr(sale.OCR_SALE_STOCK, 'detect_and_ocr', rows)
    assert main.sell_guide_goods() >= 3 * sale.sale_boosted_price(free.price)
    assert set(stock) == ({ordered} if kept else set())


def test_sale_under_the_reward_page(monkeypatch):
    # live 12-22: after 确认 the page 获得 lay over the counter, the sale of 316980 was taken for a failed one
    from types import SimpleNamespace

    from assets.base.popup.asset import GET_REWARD
    from tasks.home import sale

    main = sale.HomeSale.__new__(sale.HomeSale)
    clicks = []
    state = {'page': 'sale', 'frames': 0}
    shows = {'sale': (SALE_CHECK, SALE_TITLE), 'cart': (SALE_CHECK, SALE_TITLE, SALE_CONFIRM),
             'dialog': (POPUP_CONFIRM,), 'opening': (), 'reward': (GET_REWARD,), 'closing': (),
             'sold': (SALE_CHECK, SALE_TITLE, SALE_CONFIRM)}
    after = {'HOME_SALE_ITEM': 'cart', 'SALE_CONFIRM': 'dialog', 'POPUP_CONFIRM': 'opening', 'GET_REWARD': 'closing'}

    def click(button):
        assert button.name in after and state['page'] != 'sold', button
        clicks.append(button.name)
        state['page'] = after[button.name]

    def loop(self, skip_first=True, timeout=0):
        for _ in range(12):
            # the pages that only fade pass by themselves
            state['page'] = {'opening': 'reward', 'closing': 'sold'}.get(state['page'], state['page']) \
                if state['frames'] % 3 == 2 else state['page']
            state['frames'] += 1
            yield

    def appear(self, button, *args, **kwargs):
        return button in shows[state['page']]

    def appear_then_click(self, button, interval=0):
        if appear(self, button):
            click(button)
            return True
        return False

    main.device = SimpleNamespace(image=None)
    monkeypatch.setattr(sale.HomeSale, 'loop', loop)
    monkeypatch.setattr(sale.HomeSale, 'appear', appear)
    monkeypatch.setattr(sale.HomeSale, 'appear_then_click', appear_then_click)
    monkeypatch.setattr(sale.HomeSale, 'click_interval', lambda self, button, interval: click(button) or True)
    week = {'sale': 0, 'cart': 0, 'sold': 316980}
    monkeypatch.setattr(sale, 'sale_week', lambda image, expected=None: week.get(state['page']))
    monkeypatch.setattr(sale.OCR_SALE_INCOME, 'ocr_single_line', lambda image: 316980)
    monkeypatch.setattr(sale.OCR_SALE_DIALOG, 'ocr_dialog', lambda image: '是否确认出售选中的货品?')
    offer = SimpleNamespace(name='灵角摆饰', count=1174, unit_price=270, proceeds=316980,
                            button=ClickButton((580, 280, 700, 320), name='HOME_SALE_ITEM'))
    assert main.sale_one(offer, 0) is True
    # 获得 is tapped once, and nothing after it
    assert clicks == ['HOME_SALE_ITEM', 'SALE_CONFIRM', 'POPUP_CONFIRM', 'GET_REWARD']


class TestCoins:
    @pytest.mark.parametrize('text, coins', [
        ('806482', 806482), ('1m', 1_000_000), ('1.2m', 1_100_000), ('1.1M', 1_000_000), ('12m', 11_000_000),
        ('49.6万', 495_000), ('112万', 1_110_000), ('1.0K', 1000), ('1,123,462', 1123462),
        ('', 0), ('m', 0), ('1x', 0), ('806 482', 806482)])
    def test_at_least(self, text, coins):
        assert OCR_ORDER_COIN.format_result(text) == coins

    def test_a_fall_nobody_paid_for(self):
        now = datetime(2026, 12, 22, 10, 28, tzinfo=timezone.utc)
        hour = timedelta(hours=1)
        assert not coin_plausible(806482, now - hour, 1, now)
        assert not coin_plausible(806482, now - hour, 0, now)
        assert coin_plausible(1123462, now - hour, 1_000_000, now)
        assert coin_plausible(806482, now - hour, 306482, now)
        assert coin_plausible(806482, now - hour, 5_000_000, now)
        # a small balance may be spent, an old one too: the record is not stuck on it
        assert coin_plausible(15000, now - hour, 20, now)
        assert coin_plausible(806482, now - 25 * hour, 1200, now)
        assert coin_plausible(0, None, 22890, now)

    def test_the_board_keeps_the_last_read(self, monkeypatch):
        main = Home(Config('template', task='Home'), device=SimpleDevice())
        main.config.HomeCoin.set(806482)
        for text, noted in (('1', 806482), ('806000', 806000), ('1m', 1_000_000)):
            coins = OCR_ORDER_COIN.format_result(text)
            monkeypatch.setattr(OCR_ORDER_COIN, 'ocr_single_line', lambda image, c=coins: c)
            main.get_order_coin()
            assert main.config.HomeCoin.Value == noted


class SimpleDevice:
    image = None


def test_week_cap_misread(monkeypatch):
    from tasks.home import sale
    # live 12-23 16:14: the page stood still, the cap read 1000000 on six frames in a row and nothing was sold
    reads = {'text': (651074, 348926, 1000000)}
    monkeypatch.setattr(sale.OCR_SALE_WEEK, 'ocr_single_line', lambda image: reads['text'])
    assert sale.sale_week(None) is None
    assert sale.sale_week(None, expected=651074) == 651074
    # another count is not taken without its cap
    assert sale.sale_week(None, expected=609872) is None
    reads['text'] = (609872, 9390128, 10000000)
    assert sale.sale_week(None, expected=651074) == 609872
