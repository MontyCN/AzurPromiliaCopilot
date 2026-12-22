from alasio.testing.screenshot import image

from assets.home.hatch.asset import HATCH_CARD_SHORT, HATCH_CARDS_CHECK, HATCH_CARDS_USE, HATCH_START
from module.config.config_file import ConfigFile
from tasks.base.page import page_home_hatch
from tasks.codex.record import CodexRecord
from tasks.home.hatch import OCR_CARD_NAME, card_tile, egg_candidates
from tasks.home.home import HomeHatchTask
from tasks.kibo.card import CARDS
from tasks.kibo.keywords import KiboEgg


def ids(eggs):
    return sorted(e.id for e in eggs)


def codex(tmp_path, collected=()):
    record = CodexRecord(ConfigFile('apc', 'codex', folder=str(tmp_path)))
    record.update(collected, now=1)
    return record


class TestEggLabel:
    def test_full_name(self):
        assert ids(egg_candidates('小雪狼蛋')) == [30004004]
        # two eggs share the name
        assert ids(egg_candidates('普通奇波蛋·火')) == [30102001, 30202001]

    def test_cut_name(self):
        # the decoration in front of a label reads as dots
        assert ids(egg_candidates('. 普通的恩赞...')) == [20101001]
        fire = egg_candidates('普通奇波蛋...')
        assert len(fire) == 18 and all(e.cn.startswith('普通奇波蛋') for e in fire)
        assert ids(egg_candidates('恒光的星云...')) == [50001004]

    def test_unreadable(self):
        assert egg_candidates('') == []
        assert egg_candidates('...') == []


class TestHatchPanel:
    @image('home/hatch_panel_ready.webp')
    def test_options(self, main: HomeHatchTask, tmp_path):
        main._hatch_codex = codex(tmp_path)
        options = main.hatch_egg_options()
        # the 4 eggs in no slot, random eggs
        assert len(options) == 4
        assert all(ids(eggs) == [20101001] for _, _, eggs in options)
        assert all(rank[0] == 4 for rank, _, _ in options)
        rank, eggs = main.hatch_selected()
        assert ids(eggs) == [30102001, 30202001] and rank[0] == 4

    @image('home/hatch_panel_free_egg.webp')
    def test_selected(self, main: HomeHatchTask, tmp_path):
        main._hatch_codex = codex(tmp_path)
        rank, eggs = main.hatch_selected()
        assert ids(eggs) == [20101001]


class TestUnstaffed:
    """
    A hatchery without a kibo (a new 孵化桩, 派驻 + over its tile, production 12-03 20:58): no 孵化效率 label,
    the title 孵化桩 tells the page. It hatches all the same, in 5 h instead of 3 h 20 min with a 照料 kibo.
    """

    @image('home/hatch_unstaffed.webp')
    def test_page(self, main: HomeHatchTask):
        assert main.ui_get_current_page() == page_home_hatch
        assert main.hatch_idle_rows() == 4

    @image('home/hatch_unstaffed_free_egg.webp')
    def test_start(self, main: HomeHatchTask, tmp_path):
        assert main.ui_page_appear(page_home_hatch)
        # a free egg selected: 开始孵化 for 5小时0分钟 (当前选择的星结卡不足: the chooser takes a card)
        assert main.appear(HATCH_START)
        main._hatch_codex = codex(tmp_path)
        rank, eggs = main.hatch_selected()
        assert ids(eggs) == [20101001]

    @image('home/produce_furnace_bronze.webp')
    def test_other_building(self, main: HomeHatchTask):
        # the title of another building is no hatchery
        assert not main.ui_page_appear(page_home_hatch)


class TestSelected:
    """
    Which egg of the grid the egg card shows: its nest lost the look of an egg not selected (HATCH_EGG) and the
    card's title is one of the eggs of its label. The select loop taps until this holds (style review #9).
    """

    def options_by_column(self, main, tmp_path):
        main._hatch_codex = codex(tmp_path)
        return {button.nest[:2]: (button, eggs) for _, button, eggs in main.hatch_egg_options()}

    @image('home/hatch_unstaffed_free_egg.webp')
    def test_fourth_selected(self, main: HomeHatchTask, tmp_path):
        options = self.options_by_column(main, tmp_path)
        # the 4th egg of the first row (rim at x 630) is selected, the 1st is not
        assert main.hatch_selected_is(*options[(630, 194)])
        assert not main.hatch_selected_is(*options[(376, 194)])

    @image('home/hatch_unstaffed.webp')
    def test_first_selected(self, main: HomeHatchTask, tmp_path):
        options = self.options_by_column(main, tmp_path)
        assert main.hatch_selected_is(*options[(376, 194)])
        assert not main.hatch_selected_is(*options[(461, 194)])
        # the first egg of the second row, the same kind, is not either
        assert not main.hatch_selected_is(*options[(376, 293)])

    @image('codex/hatch_panel_dawn.webp')
    def test_dark_egg(self, main: HomeHatchTask, tmp_path):
        # a 曦光之蛋 never has the look of HATCH_EGG: the title tells it, the card shows a 普通的恩赞奇波蛋
        main._hatch_codex = codex(tmp_path)
        dawn = next((button, eggs) for _, button, eggs in main.hatch_egg_options()
                    if [e.cn for e in eggs] == ['曦光之蛋'])
        assert not main.hatch_selected_is(*dawn)


class TestDawnEgg:
    @image('codex/hatch_panel_dawn.webp')
    def test_free_eggs(self, main: HomeHatchTask, tmp_path):
        # 7 普通的恩赞奇波蛋 and a dark 曦光之蛋 in no slot, the first selected; no card of the default kind left
        assert main.ui_get_current_page() == page_home_hatch
        assert len(main.hatch_free_eggs()) == 8
        assert main.appear(HATCH_CARD_SHORT)
        main._hatch_codex = codex(tmp_path, collected=[500258])
        options = main.hatch_egg_options()
        # 曦光之蛋 first: six species the codex lacks
        rank, egg, eggs = options[0]
        assert [e.cn for e in eggs] == ['曦光之蛋'] and rank[0] == 0
        x1, y1, x2, y2 = egg.button
        assert 545 <= (x1 + x2) // 2 <= 600 and 240 <= (y1 + y2) // 2 <= 290
        assert all(ids(eggs) == [20101001] for _, _, eggs in options[1:])
        assert main.hatch_record() == (8, 0)


class TestQueue:
    @image('codex/hatch_one_started.webp')
    def test_one_hatching(self, main: HomeHatchTask, tmp_path):
        # 河狸仔蛋 hatches (孵化中), the panel offers 取消孵化 for it: 9 eggs are free
        main._hatch_codex = codex(tmp_path, collected=[500258])
        assert len(main.hatch_free_eggs()) == 9
        assert not main.appear(HATCH_START)
        assert all(ids(eggs) != [30004017] for _, _, eggs in main.hatch_egg_options())

    @image('codex/hatch_queue.webp')
    def test_queue(self, main: HomeHatchTask, tmp_path):
        # one egg hatches at a time: 河狸仔蛋 孵化中, 小雪狼蛋 / 普通的恩赞 / 曦光之蛋 队列中 (等待中), 6 eggs free
        main._hatch_codex = codex(tmp_path, collected=[500258])
        assert len(main.hatch_free_eggs()) == 6
        assert main.hatch_record() == (6, 4)
        options = main.hatch_egg_options()
        assert all(ids(eggs) == [20101001] for _, _, eggs in options)

    @image('home/hatch_building_idle.webp')
    def test_number(self, main: HomeHatchTask):
        tile, state = main.hatch_tiles()[0]
        assert main.hatch_tile_number(tile) == 11


class TestCardChooser:
    @image('codex/hatch_cards.webp')
    def test_counts(self, main: HomeHatchTask):
        assert main.appear(HATCH_CARDS_CHECK)
        counts = main.hatch_card_counts()
        assert [counts[card] for card in CARDS[:5]] == [0, 74, 0, 52, 12]
        assert OCR_CARD_NAME.ocr_single_line(main.device.image) == "普通的星结卡"
        tile, _ = card_tile(1)
        assert 440 <= (tile.button[0] + tile.button[2]) // 2 <= 520

    @image('codex/hatch_cards_green.webp')
    def test_selected(self, main: HomeHatchTask):
        assert OCR_CARD_NAME.ocr_single_line(main.device.image) == "奇特的星结卡"
        assert main.appear(HATCH_CARDS_USE)

    @image('codex/hatch_panel_dawn.webp')
    def test_not_chooser(self, main: HomeHatchTask):
        assert not main.appear(HATCH_CARDS_CHECK)


class TestShowcase:
    @image('home/hatch_showcase.webp')
    def test_note(self, main: HomeHatchTask, tmp_path):
        record = codex(tmp_path, collected=[500258])
        main._hatch_codex = record
        species = main.hatch_showcase_note()
        assert species.cn == '火花雀'
        assert record.has(500156)
        assert CodexRecord(record.file).has(500156), 'saved'
        # seen again: nothing new
        assert main.hatch_showcase_note().cn == '火花雀'

    @image('home/hatch_showcase.webp')
    def test_special(self, main: HomeHatchTask, tmp_path, monkeypatch):
        # The name of a special kibo carries its word; no capture of a special hatch yet, the name is put in
        import module.notify
        import tasks.combat.boss_catch
        from tasks.home import hatch
        from tasks.kibo.shiny import ShinyRecord
        sent = []
        shiny = ShinyRecord(ConfigFile('apc', 'kibo_shiny', folder=str(tmp_path)))
        monkeypatch.setattr(hatch.ShinyRecord, 'for_config', classmethod(lambda cls, config: shiny))
        monkeypatch.setattr(module.notify, 'notify_shiny', lambda config, **kwargs: sent.append(kwargs) or True)
        monkeypatch.setattr(tasks.combat.boss_catch, 'mask_and_save_boss_screenshot', lambda image, prefix='': prefix)
        monkeypatch.setattr(hatch.OCR_SHOWCASE_NAME, 'ocr_single_line', lambda *args, **kwargs: '异色火花雀')
        main._hatch_codex = codex(tmp_path, collected=[500258])
        assert main.hatch_showcase_note().cn == '火花雀'
        assert [(r['status'], r['name']) for r in shiny.rows] == [('hatched', '异色火花雀')]
        assert [s['label'] for s in sent] == ['异色火花雀']

    def test_egg_keywords(self):
        assert KiboEgg.find('火花雀蛋').pet == 500156


class TestHiddenLabel:
    """
    A bubble over a tile of the building list hides its NO.x and its name (NO.18 on 12-04, read as NO.0 and visited
    twice). The number is told by the tile's place: three columns, numbered row by row, a readable label of the view
    gives the others.
    """

    @image('home/hatch_list_bubbles.webp')
    def test_number_by_place(self, main: HomeHatchTask):
        from module.base.button import ClickButton
        tiles = {main.hatch_tile_number(tile): state for tile, state in main.hatch_tiles()}
        assert tiles == {18: '空闲中'}
        # the bubbles of goods over NO.16 (闪锡矿场) and NO.14 (纺车) hide their labels
        assert main.hatch_tile_number(ClickButton((228, 547, 277, 596))) == 16
        assert main.hatch_tile_number(ClickButton((517, 292, 566, 341))) == 14

    @image('home/hatch_list_bubbles.webp')
    def test_hatchery_label_hidden(self, main: HomeHatchTask):
        # NO.18 itself under a bubble: its label painted over with the list's background
        image = main.device.image
        image[450:500, 745:835] = image[450:500, 1000:1090]
        (tile, state), = main.hatch_tiles()
        assert main.hatch_tile_number(tile) == 18
