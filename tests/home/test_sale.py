import os

import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from assets.home.farm.asset import AUTO_SEED, AUTO_SEED_ON, HIGH_STAR_SEED, HIGH_STAR_SEED_ON
from assets.home.hub.asset import HOME_GOTO_SALE
from assets.home.sale.asset import (
    SALE_CHECK, SALE_CONFIRM, SALE_MAX_MODE, SALE_REPORT_CLOSE, SALE_SORT_OFF, SALE_TITLE)
from module.base.button import get_button
from module.base.lang import set_game_lang
from module.config.config import Config
from tasks.base.page import page_home
from tasks.home.home import Home
from tasks.home.keywords import HomeOrder, HomeSellPrice
from tasks.home.sale import (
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
    monkeypatch.setattr(sale.HomeSale, 'sale_used', lambda self, skip_first=True: 0)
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
    monkeypatch.setattr(sale.HomeSale, 'sale_used', lambda self, skip_first=True: 0)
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
