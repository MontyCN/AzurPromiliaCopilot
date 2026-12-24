"""
Pages of the training sims on the CN client, frames of 2026-12-23 and 12-24
"""
import pytest
from alasio.testing.screenshot import image

from assets.event.sim.asset import SIM_BACK, SIM_EARLY_CHECK
from tasks.base.guide import read_guide
from tasks.event.keywords import GameEvent
from tasks.event.sim import page, run, shop
from tasks.event.sim.sim import OCR_SIM_TITLE, EventSim


@image('event/sim/sim_memory_60001.webp')
def test_memories(main: EventSim):
    main.sim_load(60001)
    assert main.appear(SIM_BACK) and main.sim_page() == ''
    assert main.sim_memories_shown() == {101, 102, 103, 104}


@image('event/sim/sim_early_60002.webp')
def test_early(main: EventSim, monkeypatch):
    main.sim_load(60002)
    assert main.appear(SIM_EARLY_CHECK) and main.sim_page() == ''
    main.config.EventSim.EarlyUnlock = False
    assert not main.sim_early_wanted()
    main.config.EventSim.EarlyUnlock = True
    monkeypatch.setattr(main, 'sim_map_open', lambda: False)
    assert not main.sim_early_wanted()
    monkeypatch.setattr(main, 'sim_map_open', lambda: True)
    assert main.sim_early_wanted()


@image('event/sim/sim_first_hub.webp')
def test_title(main: EventSim):
    assert GameEvent.find_ocr(OCR_SIM_TITLE.ocr_single_line(main.device.image)) == GameEvent.find(60002)


class TestCounter:
    """The 3 of the total is drawn as no glyph that is known, OCR reads 213 and 213444 for 2/3"""
    @image('event/sim/sim_run_60002.webp')
    def test_actions(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_page() == 'run'
        assert main.sim_read_actions() == 2

    @image('event/sim/sim_outing_60002.webp')
    def test_points(self, main: EventSim):
        main.sim_load(60002)
        assert main.sim_read_points() == 2

    @image('event/sim/sim_outing_60002.webp')
    @pytest.mark.parametrize('text, value', [
        ('·213444', 2), ('·313444', 3), ('YS ·313', 3), ('113', 1), ('013', 0), ('2/3', 2), ('1112/3', 2),
        ('YS', None)])
    def test_slash_as_one(self, main: EventSim, monkeypatch, text, value):
        monkeypatch.setattr(page.SIM_DIGITS, 'read', lambda *_, **__: '')
        monkeypatch.setattr(page.Ocr, 'ocr_single_line', lambda *_: text)
        assert main.sim_read_points() == value


class TestPanelGuide:
    """The first event of the first run: the panel stays bright under the guide and one button reacts"""
    @image('event/sim/sim_guide_card_60002.webp')
    def test_card(self, main: EventSim, monkeypatch):
        self.press(main, monkeypatch, 'card', (548, 549))

    @image('event/sim/sim_guide_option_60002.webp')
    def test_option(self, main: EventSim, monkeypatch):
        self.press(main, monkeypatch, 'text', (549, 550))

    @image('event/sim/sim_guide_confirm_60002.webp')
    def test_confirm(self, main: EventSim, monkeypatch):
        self.press(main, monkeypatch, 'text_button', (667, 668))

    def press(self, main, monkeypatch, name, middle):
        clicks = []
        monkeypatch.setattr(main.device, 'click', lambda button, *_, **__: clicks.append(button))
        main.sim_load(60002)
        assert main.sim_page() == name
        assert main.handle_sim_guide(name)
        x1, y1, x2, y2 = main.sim_lit_button()
        assert [button.name for button in clicks] == ['SIM_GUIDE_LIT']
        assert 820 <= x1 < x2 <= 1220
        assert middle[0] - 20 <= y1 < middle[0] < y2 <= middle[1] + 20

    @image('event/sim/sim_outing_60002.webp')
    def test_no_guide(self, main: EventSim):
        assert main.sim_lit_button() is None

    @image('event/sim/jp_sim_options_60002.webp')
    def test_no_guide_on_a_card(self, main: EventSim):
        assert main.sim_lit_button() is None


@image('event/sim/sim_guide_tab_60002.webp')
def test_guide_in_the_shop(main: EventSim, monkeypatch):
    # Its star has 0.935
    clicks = []
    monkeypatch.setattr(main.device, 'click_record_clear', lambda: None, raising=False)
    monkeypatch.setattr(main.device, 'click', lambda button, *_, **__: clicks.append(button))
    main.sim_load(60002)
    assert main.sim_page() == 'shop'
    assert main.handle_sim_guide('shop')
    assert [button.name for button in clicks] == ['SIM_GUIDE']


@image('event/sim/sim_guide_use_60002.webp')
def test_guide_with_a_portrait(main: EventSim):
    # On the page of 试炼. The portrait takes the bubble down to 0.57 white
    main.sim_load(60002)
    text, (x1, y1, x2, y2) = read_guide(main.device.image)
    assert text == '点击使用结局'
    assert 900 < x1 < x2 < 1200 and 645 < y1 < y2 < 690
    assert main.sim_guide_step(text, '', (x1, y1, x2, y2))


@image('event/sim/sim_train_60002.webp')
def test_level_three(main: EventSim):
    # Its 3 is none of the known glyphs, the page waited for it until the game counted as stuck
    main.sim_load(60002)
    assert main.sim_page() == 'train'
    training = main.sim_read_training()
    assert training.level == 3 and training.fail == 0


class TestVoucher:
    @image('event/sim/sim_guild_buy_60002.webp')
    def test_buy(self, main: EventSim, monkeypatch):
        # 狩猎凭证·三
        main.sim_load(60002)
        assert main.sim_page() == 'guild'
        assert main.sim_hunt_shown() == 3
        clicks = []
        monkeypatch.setattr(main.device, 'click', lambda button, *_, **__: clicks.append(button.name))
        pick = next(i for i, goods in main.sim.goods.items()
                    if goods['kind'] == shop.KIND_VOUCHER and goods['order'] == 3)
        monkeypatch.setattr(main, 'sim_hunt_choice', lambda: pick)
        main.sim_guild_timer.clear()
        main.sim_on_guild()
        assert clicks == ['SIM_HUNT_BUY']

    @image('event/sim/sim_outing_60002.webp')
    @pytest.mark.parametrize('text, number', [
        ('狩猎凭证·七', 7), ('狩猎凭证·一', 1), ('狩猎凭证3', 3), ('狩猟手形・5', 5), ('', None), ('冒险公会', None)])
    def test_number(self, main: EventSim, monkeypatch, text, number):
        monkeypatch.setattr(shop.OCR_SIM_HUNT, 'ocr_single_line', lambda *_: text)
        assert main.sim_hunt_shown() == number


@image('event/sim/sim_run_60002.webp')
def test_every_fight_counts_its_own_clicks(main: EventSim, monkeypatch):
    # The questions about seen stories of two fights of one trial reached the limit
    calls = []

    class Fight:
        def __init__(self, **_):
            pass

        def combat_execute(self):
            calls.append('fight')

    monkeypatch.setattr(run, 'SimFight', Fight)
    monkeypatch.setattr(main.device, 'click_record_clear', lambda: calls.append('clear'), raising=False)
    main.sim_load(60002)
    main.sim_fight()
    main.sim_fight()
    assert calls == ['clear', 'fight'] * 2
