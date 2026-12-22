"""
The game's own words that the code compares text with, in the language of the game.

Code names a word by its CN text, ``has_word(text, '限购')``. The word is looked up in ``words_jp.json``
(CN -> JP, taken from the ``words`` table of the two clients, plus the words read off the JP screens), and a
text matches if it holds the CN word or any JP word of it. CN and JP words never meet on one screen, so
matching both is safe whichever server is connected, and a constant defined at import needs no language.
"""
import json
import re
from pathlib import Path

from alasio.ext.cache import cached_property

_FILE = Path(__file__).with_name('words_jp.json')


class _Words:
    @cached_property
    def jp(self) -> "dict[str, list[str]]":
        return json.loads(_FILE.read_text(encoding='utf-8'))


_WORDS = _Words()

# Old forms the OCR model gives for the kanji of the JP screens (農園內 for 農園内, 出擊中 for 出撃中), and the new ones
_OLD_KANJI = str.maketrans(
    '內擊戰歸黃藏變對發當點團圖學實寫寶專從應戲擇擧收數會樂樓檢權殘氣淨滿澤燒營獨獸畫盡禮稱穩經綠總繪繼續聲臺與舊藥處號裝覺覽'
    '觀觸讀讓豐賣踐輕轉遞遲邊釋鐵關雜靈顏顯驅驗騷鬪鹽齡龍',
    '内撃戦帰黄蔵変対発当点団図学実写宝専従応戯択挙収数会楽楼検権残気浄満沢焼営独獣画尽礼称穏経緑総絵継続声台与旧薬処号装覚覧'
    '観触読譲豊売践軽転逓遅辺釈鉄関雑霊顔顕駆験騒闘塩齢竜',
)


def new_kanji(text):
    """
    Returns:
        str: The text with the new forms of the kanji, as the JP client writes them
    """
    return str(text).translate(_OLD_KANJI)


def variants(cn):
    """
    Args:
        cn (str): A word as the CN client shows it

    Returns:
        tuple[str, ...]: The word in CN, then every JP text of it
    """
    return (cn, *_WORDS.jp.get(cn, ()))


def has_word(text, cn):
    """
    Args:
        text (str): Text read off the screen
        cn (str): The word, as the CN client shows it

    Returns:
        bool: If the text holds the word in either language
    """
    text = new_kanji(text)
    return any(new_kanji(word) in text for word in variants(cn))


def has_any_word(text, *cns):
    return any(has_word(text, cn) for cn in cns)


def word_pattern(cn):
    """
    Returns:
        str: A regex group matching the word in either language, to build patterns from
    """
    return '(?:' + '|'.join(re.escape(word) for word in variants(cn)) + ')'


def is_row(text, cn):
    """
    A row of the interact column is the word, or the part of it the screen leaves: a long JP row slides under the
    action buttons and OCR reads its first characters (ソザンカのはしごを for the whole row), with a stray character
    after them at times.

    Args:
        text (str): Text read off the screen
        cn (str): The word, as the CN client shows it

    Returns:
        bool:
    """
    text = ''.join(str(text).split())
    n = len(text)
    for word in variants(cn):
        if text == word:
            return True
        if len(word) >= 8 and 7 <= n <= len(word) + 1 and word.startswith(text[:n - 1]):
            return True
    return False


def row_word(text, cns):
    """
    Args:
        text (str): A row read off the screen
        cns (Iterable[str]): Words, as the CN client shows them

    Returns:
        str | None: The CN word the row is, the first of them, or None. Code that compares a row with a CN word
            with == or in works on the word this returns whatever the language of the screen
    """
    for cn in cns:
        if is_row(text, cn):
            return cn
    return None
