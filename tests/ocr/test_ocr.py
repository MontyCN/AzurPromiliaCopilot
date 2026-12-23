import numpy as np
from alasio.testing.screenshot import image

from module.base.button import ClickButton
from module.ocr.ocr import Ocr, OcrResultButton
from tasks.dungeon.dungeon import OCR_DUNGEON_CARDS, Dungeon
from tasks.dungeon.keywords import DailyDungeon

SILVER = DailyDungeon.find('银光闪闪')
CRYSTAL = DailyDungeon.find('结晶萃取')


class StageOcr(Ocr):
    # 银光闪闪 推荐等级20 -> 银光闪闪
    OCR_REPLACE = {'cn': [('推荐等级.*', '')]}
    OCR_MATCH = {'cn': [
        # 银光内闪, 银光闪
        (SILVER, '银光[闪内]闪'),
        (SILVER, '银光闪'),
        (CRYSTAL, '结晶[萃苹]取'),
    ]}


class TestAfterProcess:
    def test_replace_and_match(self):
        ocr = StageOcr((0, 0, 10, 10), name='Stage')
        assert ocr.after_process('银光内闪') == '银光闪闪'
        assert ocr.after_process('银光闪') == '银光闪闪'
        assert ocr.after_process('银光闪闪推荐等级20') == '银光闪闪'
        assert ocr.after_process('结晶苹取') == '结晶萃取'
        # Full-width to half-width first, as before
        assert ocr.after_process(' １２ ') == '12'
        # Not a rule: unchanged; a rule matches the whole text only
        assert ocr.after_process('千锤百炼') == '千锤百炼'
        assert ocr.after_process('银光内闪闪') == '银光内闪闪'

    def test_no_rules(self):
        assert Ocr((0, 0, 10, 10)).after_process('银光内闪') == '银光内闪'
        assert Ocr((0, 0, 10, 10)).ocr_match is None


class TestMatchResult:
    def test_keyword(self):
        assert Ocr._match_result('银光闪闪II', [DailyDungeon]) is SILVER
        assert Ocr._match_result('毫不相干', [DailyDungeon]) is None
        # A number is no name
        assert Ocr._match_result('101', [DailyDungeon]) is None

    def test_candidates(self):
        assert Ocr._match_result('银光闪闪', [DailyDungeon], candidates=[CRYSTAL]) is None
        assert Ocr._match_result('结晶萃取', [DailyDungeon], candidates=[CRYSTAL]) is CRYSTAL

    def test_str(self):
        # A plain str: the texts that contain it
        assert Ocr._match_result('已领取', ['领取']) == '领取'
        assert Ocr._match_result('前往', ['领取', '前往']) == '前往'
        assert Ocr._match_result('进行中', ['领取']) is None


class TestTextLines:
    @image('shop/mall_crisis.webp')
    def test_same_as_all_at_once(self, main: Dungeon):
        ocr = Ocr((430, 140, 930, 400), name='Lines')
        every = [(r.box, r.ocr_text) for r in ocr.detect_and_ocr(main.device.image)]
        lines = ocr.text_lines(main.device.image)
        dark = [(r.box, r.ocr_text) for r in lines.read(lambda line: line.dark)]
        texts = [text for _, text in dark]
        # The names, not the limits, countdowns and prices of the same cards
        assert {'潜能训练补给*100', '幻彩的灵粹', '涌动的灵粹'} <= set(texts)
        assert not [text for text in texts if '限购' in text or '小时' in text or text.isdigit()]
        assert set(dark) < set(every)
        assert [(r.box, r.ocr_text) for r in lines.read(lambda line: True)] == every

    def test_nothing_there(self):
        lines = Ocr((0, 0, 200, 100), name='Lines').text_lines(np.zeros((720, 1280, 3), dtype=np.uint8))
        assert lines.read(lambda line: True) == []


class TestMatchedOcr:
    @image('dungeon/catalog.webp')
    def test_cards(self, main: Dungeon):
        results = Ocr(OCR_DUNGEON_CARDS).matched_ocr(main.device.image, DailyDungeon)
        assert {r.matched_keyword.cn for r in results} == {'银光闪闪', '结晶萃取', '千锤百炼'}
        for result in results:
            assert isinstance(result, OcrResultButton)
            assert isinstance(result.button, ClickButton)
            assert result.area == result.box and result.text == result.ocr_text
            x1, y1, x2, y2 = result.area
            assert OCR_DUNGEON_CARDS[0] <= x1 < x2 <= OCR_DUNGEON_CARDS[2]
        # Restricted to one keyword
        results = Ocr(OCR_DUNGEON_CARDS).matched_ocr(main.device.image, DailyDungeon, candidates=[CRYSTAL])
        assert [r.matched_keyword for r in results] == [CRYSTAL]
