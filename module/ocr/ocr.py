import re
import time
from copy import copy
from datetime import timedelta

import cv2
import numpy as np

from alasio.base.image.imfile import crop
from alasio.ext.cache import cached_property
from alasio.logger import logger

from module.base.button import ClickButton, get_button
from module.base.number import AMOUNT, scale
from module.base.private import hide_names
from module.ocr.models import OCR_MODEL


def area_offset(area, offset):
    return (area[0] + offset[0], area[1] + offset[1], area[2] + offset[0], area[3] + offset[1])


def to_halfwidth(text):
    """
    Full-width characters to half-width, the game mixes both in numbers and punctuations
    """
    out = []
    for char in text:
        code = ord(char)
        if code == 0x3000:
            code = 0x20
        elif 0xFF01 <= code <= 0xFF5E:
            code -= 0xFEE0
        out.append(chr(code))
    return ''.join(out)


class BoxedResult:
    def __init__(self, box, ocr_text, score):
        """
        Args:
            box (tuple[int, int, int, int]): (x1, y1, x2, y2) on the screenshot
            ocr_text (str):
            score (float):
        """
        self.box = tuple(int(v) for v in box)
        self.ocr_text = ocr_text
        self.score = score

    def __str__(self):
        return f'BoxedResult(box={self.box}, ocr_text={self.ocr_text!r}, score={self.score:.2f})'

    __repr__ = __str__

    @property
    def button(self):
        return ClickButton(self.box, name=f'OCR_{self.ocr_text}')

    @property
    def center(self):
        return (self.box[0] + self.box[2]) // 2, (self.box[1] + self.box[3]) // 2


class OcrResultButton(BoxedResult):
    """
    A detected text that is a keyword, what matched_ocr() returns (SRC module/ocr/ocr.py:19-66).
    `.button` is the ClickButton of the text, as on any BoxedResult.
    """

    def __init__(self, result, matched_keyword):
        """
        Args:
            result (BoxedResult):
            matched_keyword (Keyword | str): The keyword, or the plain str the text contains
        """
        super().__init__(result.box, result.ocr_text, result.score)
        self.matched_keyword = matched_keyword

    def __str__(self):
        return f'OcrResultButton({self.matched_keyword}, box={self.box}, ocr_text={self.ocr_text!r})'

    __repr__ = __str__

    @property
    def area(self):
        return self.box

    @property
    def text(self):
        return self.ocr_text


class TextLine:
    """A line of text found on the screenshot, not read yet, see Ocr.text_lines()"""

    def __init__(self, box, image):
        """
        Args:
            box (tuple[int, int, int, int]): (x1, y1, x2, y2) on the screenshot
            image (np.ndarray): The picture of the line
        """
        self.box = box
        self.image = image

    @cached_property
    def dark(self):
        """
        Returns:
            bool: If it is dark text on a lighter background, whatever the brightness of both: most of the pixels
                of a line are its background
        """
        low, middle, high = np.percentile(self.image.mean(axis=2), [10, 50, 90])
        return bool(middle - low > high - middle)


class TextLines:
    """
    The lines of an area, each read once when it is asked for. Finding the lines of a page takes a second or less, to
    read all 50 of them five to twelve: read the ones that decide something.

        lines = OCR_GRID.text_lines(self.device.image)
        names = lines.read(lambda line: line.dark)
    """

    def __init__(self, ocr, image):
        """
        Args:
            ocr (Ocr):
            image (np.ndarray): Screenshot
        """
        start_time = time.time()
        self.ocr = ocr
        image = ocr.pre_process(crop(image, ocr.area, copy=False))
        self.lines = [TextLine(area_offset(area, ocr.area[:2]), line) for area, line in OCR_MODEL.det(image)]
        # Index of the line -> what it says, None if nothing
        self._read = {}
        ocr._log(f'{len(self.lines)} lines', start_time)

    def read(self, keep):
        """
        Args:
            keep (callable): (TextLine) -> bool, the lines to read

        Returns:
            list[BoxedResult]: From top to bottom, as of detect_and_ocr()
        """
        start_time = time.time()
        kept = [index for index, line in enumerate(self.lines) if keep(line)]
        new = [index for index in kept if index not in self._read]
        if new:
            texts = OCR_MODEL.rec_lines([self.lines[index].image for index in new])
            for index, (text, score) in zip(new, texts):
                text = self.ocr.after_process(text)
                self._read[index] = BoxedResult(self.lines[index].box, text, score) if text else None
            self.ocr._log([self._read[index].ocr_text for index in new if self._read[index]], start_time)
        # Copies, a merge changes the results it is given
        return self.ocr.merge_results([copy(self._read[index]) for index in kept if self._read[index]])


class Ocr:
    # Merge results with box distance <= thres
    merge_thres_x = 0
    merge_thres_y = 0
    # Language of the texts, of the keyword text an OCR_MATCH rule gives
    lang = 'cn'
    # Misreads, fixed in after_process() with the raw read in a comment above the rule
    # (SRC module/ocr/ocr.py:72-77, tasks/assignment/ui.py:30-55).
    # Step 1, re.sub in order: {lang: [(pattern, replacement), ...]}
    OCR_REPLACE = {}
    # Step 2, re.fullmatch, the text becomes the one of the keyword: {lang: [(Keyword, pattern), ...]}
    OCR_MATCH = {}

    def __init__(self, button, name=None):
        """
        Args:
            button (Asset | Button | ClickButton | tuple): The area to read, an asset or (x1, y1, x2, y2)
            name (str): Name in logs
        """
        if isinstance(button, tuple):
            self.area = tuple(button)
            self.name = name if name is not None else 'Ocr'
        else:
            button = get_button(button)
            self.area = tuple(button.area)
            self.name = name if name is not None else str(button)

    def pre_process(self, image):
        """
        Args:
            image (np.ndarray): Cropped RGB image

        Returns:
            np.ndarray:
        """
        return image

    @cached_property
    def ocr_replace(self):
        """
        Returns:
            list[tuple[str, str]]: OCR_REPLACE of the language
        """
        return self.OCR_REPLACE.get(self.lang) or []

    @cached_property
    def ocr_match(self):
        """
        Returns:
            tuple[re.Pattern, dict[str, Keyword]] | None: One pattern of all the OCR_MATCH rules of the language,
                a group per keyword, and the keywords by group name. None without a rule
        """
        rules = self.OCR_MATCH.get(self.lang)
        if not rules:
            return None
        patterns = {}
        keywords = {}
        for keyword, pattern in rules:
            patterns.setdefault(keyword.name, []).append(pattern)
            keywords[keyword.name] = keyword
        pattern = re.compile('|'.join(f'(?P<{name}>{"|".join(p)})' for name, p in patterns.items()))
        return pattern, keywords

    def after_process(self, result):
        """
        Args:
            result (str): '第二行'

        Returns:
            str:
        """
        result = to_halfwidth(result).strip()
        # Step 1: string replace
        raw = result
        for pattern, replacement in self.ocr_replace:
            result = re.sub(pattern, replacement, result)
        # Step 2: regex match to keyword
        ocr_match = self.ocr_match
        if ocr_match is not None:
            pattern, keywords = ocr_match
            matched = pattern.fullmatch(result)
            if matched is not None:
                result = keywords[matched.lastgroup].text(self.lang)
        if result != raw:
            logger.attr(f'{self.name} after_process', hide_names(f'{raw} -> {result}'))
        return result

    def format_result(self, result):
        """
        Will be overridden.
        """
        return result

    def _log(self, result, start_time):
        logger.attr(name='%s %ss' % (self.name, float2str(time.time() - start_time)),
                    text=hide_names(str(result)))

    def ocr_single_line(self, image, direct_ocr=False):
        """
        Args:
            image (np.ndarray): Screenshot, or the cropped image if direct_ocr
            direct_ocr (bool): True to skip cropping

        Returns:
            Formatted result of the line
        """
        start_time = time.time()
        if not direct_ocr:
            image = crop(image, self.area, copy=False)
        image = self.pre_process(image)
        text, _ = OCR_MODEL.rec(image)
        result = self.format_result(self.after_process(text))
        self._log(result, start_time)
        return result

    def ocr_multi_lines(self, image_list):
        """
        Args:
            image_list (list[np.ndarray]): Cropped images

        Returns:
            list[tuple[str, float]]: [(text, score), ...]
        """
        start_time = time.time()
        results = []
        for image in image_list:
            text, score = OCR_MODEL.rec(self.pre_process(image))
            results.append((self.after_process(text), score))
        self._log([text for text, _ in results], start_time)
        return results

    def detect_and_ocr(self, image, direct_ocr=False):
        """
        Detect the text boxes in the area and recognize them.
        Much slower than ocr_single_line(), use it when the layout is not fixed.

        Args:
            image (np.ndarray): Screenshot
            direct_ocr (bool): True to ignore `button` attribute and feed the image to OCR model without cropping.

        Returns:
            list[BoxedResult]: Boxes are on the screenshot
        """
        start_time = time.time()
        if not direct_ocr:
            image = crop(image, self.area, copy=False)
        image = self.pre_process(image)
        results = []
        for area, text, score in OCR_MODEL.det_rec(image):
            text = self.after_process(text)
            if not text:
                continue
            if not direct_ocr:
                area = area_offset(area, self.area[:2])
            results.append(BoxedResult(area, text, score))
        results = self.merge_results(results)
        self._log([result.ocr_text for result in results], start_time)
        return results

    def text_lines(self, image):
        """
        The lines detect_and_ocr() would read, to read only some of them.

        Args:
            image (np.ndarray): Screenshot

        Returns:
            TextLines:
        """
        return TextLines(self, image)

    def ocr_dialog(self, image):
        """
        The text of a dialog, one to three centred lines somewhere in the area. ocr_single_line() squeezes the whole
        area into one line and misreads it: 是否确认出售选中的货品 came out as 是百 本以性售牌中的集 (12-22).

        Args:
            image (np.ndarray): Screenshot

        Returns:
            str: Lines joined from top to bottom
        """
        results = sorted(self.detect_and_ocr(image), key=lambda result: (result.box[1], result.box[0]))
        return ''.join(result.ocr_text for result in results)

    def merge_results(self, results):
        """
        Merge boxes on the same line that are close to each other,
        a detector splits a line at wide spaces.
        """
        if not self.merge_thres_x and not self.merge_thres_y:
            return sorted(results, key=lambda r: (r.box[1], r.box[0]))
        results = sorted(results, key=lambda r: (r.box[1], r.box[0]))
        merged = []
        for result in results:
            for prev in merged:
                same_line = abs((prev.box[1] + prev.box[3]) - (result.box[1] + result.box[3])) / 2 \
                            <= max(self.merge_thres_y, (prev.box[3] - prev.box[1]) * 0.5)
                gap = max(result.box[0] - prev.box[2], prev.box[0] - result.box[2])
                if same_line and gap <= self.merge_thres_x:
                    left, right = (prev, result) if prev.box[0] <= result.box[0] else (result, prev)
                    prev.box = (min(prev.box[0], result.box[0]), min(prev.box[1], result.box[1]),
                                max(prev.box[2], result.box[2]), max(prev.box[3], result.box[3]))
                    prev.ocr_text = left.ocr_text + right.ocr_text
                    prev.score = min(prev.score, result.score)
                    break
            else:
                merged.append(result)
        return merged

    def matched_ocr(self, image, keyword_classes, candidates=None, direct_ocr=False):
        """
        Detect the texts of the area and keep the keywords (SRC module/ocr/ocr.py:375-403).
        A text is matched by Keyword.find_ocr(): exact, the one keyword it contains, or a close one.

            cards = OCR_DUNGEON_CARDS.matched_ocr(self.device.image, DailyDungeon, candidates=tab)
            for card in cards:
                card.matched_keyword   # DailyDungeon
                card.button            # the ClickButton of its text

        Args:
            image: Screenshot
            keyword_classes: A Keyword class or a list of them. A plain str matches any text containing it,
                for a word that is no keyword yet
            candidates (list[Keyword]): Only these keywords, e.g. the stages of the current tab
            direct_ocr (bool): True to ignore the area and feed the image to the OCR model without cropping

        Returns:
            list[OcrResultButton]: From top to bottom
        """
        if not isinstance(keyword_classes, (list, tuple)):
            keyword_classes = [keyword_classes]
        results = []
        for result in self.detect_and_ocr(image, direct_ocr=direct_ocr):
            keyword = self._match_result(result.ocr_text, keyword_classes, candidates=candidates)
            if keyword is not None:
                results.append(OcrResultButton(result, keyword))
        logger.attr(f'{self.name} matched', [str(result.matched_keyword) for result in results])
        return results

    @staticmethod
    def _match_result(text, keyword_classes, candidates=None):
        """
        Args:
            text (str): OCR result
            keyword_classes (list): Keyword classes or str
            candidates (list[Keyword]):

        Returns:
            Keyword | str | None:
        """
        # A number is no name (SRC ignore_digit)
        if text.isdigit():
            return None
        for keyword_class in keyword_classes:
            if isinstance(keyword_class, str):
                if keyword_class in text:
                    return keyword_class
                continue
            pool = None
            if candidates is not None:
                pool = [keyword for keyword in candidates if isinstance(keyword, keyword_class)]
            found = keyword_class.find_ocr(text, candidates=pool)
            if found is not None:
                return found
        return None


class Digit(Ocr):
    """
    A number, e.g. "2400", "x12", "12,345"
    """

    def format_result(self, result) -> int:
        result = result.replace(',', '').replace('.', '')
        result = result.replace('O', '0').replace('o', '0').replace('l', '1').replace('I', '1')
        res = re.search(r'(\d+)', result)
        if res:
            return int(res.group(1))
        logger.warning(f'No digit found in {result!r}')
        return 0


class DigitCounter(Ocr):
    """
    A counter, e.g. "47/300"
    """

    @classmethod
    def is_format_matched(cls, result) -> bool:
        return '/' in result

    def format_result(self, result) -> "tuple[int, int, int]":
        """
        Do OCR on a counter, such as `14/15`, and returns 14, 1, 15

        Returns:
            tuple[int, int, int]: (current, remain, total), (0, 0, 0) if not a counter
        """
        result = result.replace(',', '').replace(' ', '')
        result = result.replace('O', '0').replace('o', '0').replace('l', '1').replace('I', '1')
        # the owned part may be abbreviated: 2.1万 (CN), 1.7K (JP)
        res = re.search(AMOUNT + r'/(\d+)', result)
        if res:
            current, total = int(float(res.group(1)) * scale(res.group(2))), int(res.group(3))
            return current, total - current, total
        logger.warning(f'No digit counter found in {result!r}')
        return 0, 0, 0


class Duration(Ocr):
    """
    A duration, e.g. "18小时5分钟", "05:32", "2天3小时", "01:25:30", on JP "1時間34分", "2日3時間"
    """

    def format_result(self, result) -> timedelta:
        text = result.replace(' ', '').replace('：', ':')
        res = re.search(r'(\d+):(\d+):(\d+)', text)
        if res:
            return timedelta(hours=int(res.group(1)), minutes=int(res.group(2)), seconds=int(res.group(3)))
        res = re.search(r'(\d+):(\d+)', text)
        if res:
            return timedelta(minutes=int(res.group(1)), seconds=int(res.group(2)))
        days = self._unit(text, r'(\d+)(?:天|日|d)')
        hours = self._unit(text, r'(\d+)(?:小时|时|時|h)')
        minutes = self._unit(text, r'(\d+)(?:分钟|分|m)')
        seconds = self._unit(text, r'(\d+)(?:秒|s)')
        if not (days or hours or minutes or seconds):
            logger.warning(f'No duration found in {result!r}')
        return timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)

    @staticmethod
    def _unit(text, pattern):
        res = re.search(pattern, text)
        return int(res.group(1)) if res else 0


class OcrWhiteLetterOnComplexBackground(Ocr):
    """
    White text on a moving 3D background, keep the bright pixels only
    """
    white_preprocess = True

    def pre_process(self, image):
        if self.white_preprocess:
            gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
            _, gray = cv2.threshold(gray, 190, 255, cv2.THRESH_BINARY_INV)
            image = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
        return image


def float2str(n, decimal=3):
    return str(round(n, decimal)).ljust(decimal + 2, '0')
