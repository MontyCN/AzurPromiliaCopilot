"""
The 采集 interaction at a node.

On the world HUD the interactions in range are listed right of the character, one light row each, centred on
y 364, 49 px apart: an icon and a name. A hand (GATHER_PICK) picks a plant at once; a pickaxe (GATHER_HIT)
swings at a stone or an ore, an axe (GATHER_CHOP) at a tree, until it breaks, about 5 s. A single tap does any
of them and the row goes away; what was gathered then shows as toasts left of the character, stacking upwards:
岚灵花x1, 尘石x10; a tree drops for 5 s more (软木x6, 纤维x3 ...), an ore crystal too (细碎的星结之辉x8 ...).
Several nodes in range make several rows (狼椒, 岚灵花, 狼椒): the one with the node's name is tapped. The row
shows the name of the plant, which can be shorter than the item (狼椒 for 普通狼椒); a tree (悠荡树) or an ore
(星辉矿) is named after itself, not its items (node_row_names of the game data), else the only row of its tool is
its row. Wild eggs have the row 神秘的蛋？？.
"""
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.gather.asset import GATHER_CHOP, GATHER_HIT, GATHER_PICK
from module.base.button import ClickButton
from module.ocr.ocr import Ocr
from tasks.base.ui import UI
from tasks.gather.keywords import GatherItem
from tasks.map.route.extra import load_explore_extra, node_row_names

# Column of the row icons, the list grows up and down from y 364
GATHER_ROWS = (720, 110, 800, 620)
# Toast of what was gathered, icon at x 148
GATHER_TOAST = (160, 548, 345, 578)
OCR_GATHER_TOAST = Ocr(GATHER_TOAST, name='OCR_GATHER_TOAST')
OCR_EGG_ROW = Ocr((720, 150, 1080, 560), name='OCR_EGG_ROW')


@dataclass
class GatherRow:
    button: ClickButton
    # 'pick' (hand), 'hit' (pickaxe) or 'chop' (axe)
    kind: str
    # Name on the row, e.g. 岚灵花
    name: str

    def __str__(self):
        return f'GatherRow({self.kind}, {self.name})'


def _spawner_items():
    out = {}
    for item in GatherItem.instances.values():
        for spawner in item.spawners:
            out.setdefault(spawner, []).append(item)
    return out


SPAWNER_ITEMS = _spawner_items()


# Names of a wild egg on its row and its toast, e.g. 神秘的蛋？？, 普通的恩赞奇波蛋x1
# The row of a wild egg, CN then JP (謎のタマゴ？？)
EGG_NAMES = ['神秘的蛋', '奇波蛋', '謎のタマゴ', 'キボのタマゴ']
# Tools of the categories whose rows are not named after their items: a single row of that tool is theirs
NODE_TOOLS = {'stone': ('hit',), 'ore': ('hit',), 'tree': ('chop',), 'fruit': ('hit', 'chop')}
# A bush has the row of a plant and is no node
BUSHES = ('灌木', '低木')
# Rows of these tools go on dropping after the first toast
SWING_TOOLS = ('hit', 'chop')


def node_names(stop):
    """
    Names the toast of a node can show: the items its spawner yields. Its row can also say row_names().

    Returns:
        list[str]:
    """
    target = stop.target
    if target is None:
        return []
    if target.kind == 'kibo_egg':
        return list(EGG_NAMES)
    # The row and the toast are in the language of the game, the item has its name in every language
    return [name for item in SPAWNER_ITEMS.get(target.spawner, []) for name in (item.cn, item.jp) if name]


def row_names(stop):
    """
    Names the row of a node can show: its items, and its own name where it has one (派派树 for 普通派派)

    Returns:
        list[str]:
    """
    target = stop.target
    return node_names(stop) + (node_row_names(target.spawner) if target is not None else [])


# What the OCR model takes for each other on the JP client: タカ豆 is read 夕力豆 every time (12-11), ペペツリー as
# ペペッリー, ムーンベリー as ム-ンベリー
_LOOKALIKES = str.maketrans('夕力口工二八卜千一ー−‐' 'ァィゥェォッャュョヮヵヶ',
                            'タカロエニハトチ----' 'アイウエオツヤユヨワカケ')
# Least similarity of a name with a character misread, エイジル for エイプル. 風銅鉱 and 空鉄鉱 are 0.67 and less
NAME_SIMILARITY = 0.7


def fold(text):
    """
    Returns:
        str: The text without spaces and the 普通 / 普通の of a crop item, which its row does not show, and with one
            form for characters that look alike
    """
    text = re.sub(r'\s', '', str(text or ''))
    return re.sub('^普通の?', '', text).translate(_LOOKALIKES)


@lru_cache(maxsize=1)
def known_names():
    """
    Returns:
        frozenset[str]: fold() of everything a 采集 row or its toast can name, CN and JP
    """
    names = {name for item in GatherItem.instances.values() for name in (item.cn, item.jp)}
    names.update(name for row in load_explore_extra().get('node_rows', {}).values() for name in row)
    names.update(EGG_NAMES)
    return frozenset(fold(name) for name in names if name)


def name_known(text):
    """
    Returns:
        str: The name in known_names() the OCR text is or is nearest to, '' if it is near none or to two as well
    """
    text = fold(text)
    if text in known_names():
        return text
    if len(text) < 3:
        return ''
    ranked = sorted(((SequenceMatcher(None, text, name).ratio(), name) for name in known_names()), reverse=True)
    (best, name), (second, _) = ranked[:2]
    return name if best >= NAME_SIMILARITY and best > second else ''


def name_match(text, names):
    """
    Returns:
        bool: If the OCR text is one of the names, or a part of one of at least two characters (狼椒, 普通狼椒), or
            is nearer to one of them than to any other name of the game. The name of another node is none of them:
            チシキ is not 赤チシキ
    """
    text, names = fold(text), {fold(name) for name in names if name}
    if text in known_names():
        return text in names
    if any(name in text or (len(text) >= 2 and text in name) for name in names):
        return True
    return name_known(text) in names


def node_row(rows, names, kind=''):
    """
    Args:
        rows (list[GatherRow]):
        names (list[str]): row_names()
        kind (str): Category of the node, e.g. 'tree'

    Returns:
        GatherRow | None: The first row with one of the names, else the only row of the tool the node takes, unless
            it says the name of another node (12-22 02:57: 焰光石矿 mined for a 尘石 next to it)
    """
    row = next((row for row in rows if name_match(row.name, names)), None)
    if row is None and kind in NODE_TOOLS:
        tools = [row for row in rows if row.kind in NODE_TOOLS[kind] and not (names and name_known(row.name))]
        if len(tools) == 1:
            row = tools[0]
    return row


def rows_alike(rows, row, names):
    """
    Args:
        rows (list[GatherRow]):
        row (GatherRow): The row of the node
        names (list[str]): row_names()

    Returns:
        list[GatherRow]: The rows of nodes of the same kind, the node's own among them while it is there
    """
    return [other for other in rows if other.kind == row.kind
            and (fold(other.name) == fold(row.name) or name_match(other.name, names))]


def row_unknown(rows, kind=''):
    """
    Returns:
        GatherRow | None: A row for the tool of the node whose name is none the game data has: the node is there and
            its name was not understood. The rows of other plants next to an empty spot are none
    """
    tools = NODE_TOOLS.get(kind, ('pick',))
    for row in rows:
        text = fold(row.name)
        if row.kind in tools and len(text) >= 2 and text not in BUSHES and not name_known(text) \
                and not any(name in text or text in name for name in known_names()):
            return row
    return None


def toast_name(text):
    """
    Returns:
        str: The name on a toast, without the amount, e.g. 尘石 of 尘石x10
    """
    return re.split(r'[xX×]\s*\d', text)[0].strip()


def toast_amount(text):
    """
    Args:
        text (str): OCR of a toast, e.g. 尘石x10

    Returns:
        int: The amount, 1 if none is read
    """
    found = re.search(r'[xX×]\s*(\d+)', text)
    return int(found.group(1)) if found else 1


class GatherInteract(UI):
    # Seconds to wait for the rows after arriving
    GATHER_ROW_WAIT = 2
    # Seconds from the tap to the toast, a pickaxe swings about 4 s
    GATHER_TOAST_WAIT = 10
    # A row still there this many seconds after a tap is tapped again, GATHER_TAPS times at most
    GATHER_RETAP = 2.5
    GATHER_TAPS = 3
    # After the first toast of a swing, wait until no toast showed for GATHER_SETTLE seconds, the drops of a
    # tree or a crystal are picked up one after another; GATHER_SETTLE_MAX at most
    GATHER_SETTLE = 2
    GATHER_SETTLE_MAX = 10
    # Looks from another stance before a spot counts as empty, more for an egg: its nest rests for days after that
    GATHER_LOOKS = 1
    GATHER_EGG_LOOKS = 2
    # Seconds off the world HUD that nothing explains, before a page is closed
    GATHER_AWAY = 5

    def gather_look_again(self, stop, look):
        """
        Stand and face differently at a stop that shows no row, for a class that can walk.

        Args:
            look (int): 1 for the first look again

        Returns:
            bool: If she moved
        """
        return False

    def gather_rows(self):
        """
        Returns:
            list[GatherRow]: 采集 rows on screen, from top to bottom
        """
        rows = []
        for asset, kind in ((GATHER_PICK, 'pick'), (GATHER_HIT, 'hit'), (GATHER_CHOP, 'chop')):
            for icon in self.match_multi(asset, search=GATHER_ROWS):
                x1, y1, x2, y2 = icon.area
                name = Ocr((x2 + 14, y1 - 6, x2 + 170, y2 + 6), name='OCR_GATHER_ROW').ocr_single_line(
                    self.device.image
                )
                # Tap the name, the right end of the row is under the skill buttons
                button = ClickButton((x2 + 14, y1, x2 + 110, y2), name=f'GATHER_ROW_{kind.upper()}')
                rows.append(GatherRow(button=button, kind=kind, name=name))
        rows.sort(key=lambda r: r.button.area[1])
        return rows

    # OCR of the last toast that confirmed a node, e.g. 尘石x10
    gather_toast_text = ''

    def gather_toast(self, names):
        """
        Returns:
            bool: If the toast of one of the names shows
        """
        text = OCR_GATHER_TOAST.ocr_single_line(self.device.image)
        if name_match(toast_name(text), names):
            self.gather_toast_text = text
            return True
        return False

    def gather_interact(self, stop):
        """
        Use the 采集 row of the node at a stop.

        Returns:
            str: 'done' if the reward showed, 'skip' if nothing is there (picked by hand, an empty nest) or nothing
                came of the tap, 'failed' if the row stayed after the taps or was not understood

        Pages:
            in: page_main, at the node
            out: page_main
        """
        names = node_names(stop)
        on_row = row_names(stop)
        kind = stop.target.kind if stop.target is not None else stop.kind
        logger.info(f'Gather {stop}: {names}')
        self.gather_toast_text = ''
        appear = Timer(self.GATHER_ROW_WAIT, count=3).start()
        toast = Timer(self.GATHER_TOAST_WAIT)
        retap = Timer(self.GATHER_RETAP)
        settle = Timer(self.GATHER_SETTLE)
        settled = Timer(self.GATHER_SETTLE_MAX)
        tapped = None
        taps = 0
        # Rows like the node's at the tap: as many after the drops, and the node is still there
        alike = 0
        # A drop of the node was seen
        gained = False
        # The egg row was found by its text, its icon did not match
        by_text = False
        # The toast of the node before, e.g. two 岚灵花 side by side, has to go before this one counts
        stale = False
        # Picking up a wild Kibo egg shows a full-screen '获得!' splash with no left-side toast
        saw_popup = False
        # A tap that hit something else (a facility next to the node) opened a page
        away = Timer(self.GATHER_AWAY, count=5)
        strayed = False
        looks = 0
        for _ in self.loop():
            # End
            if taps:
                if saw_popup and self.is_in_main():
                    logger.info(f'Gathered {names} (popup dismissed)')
                    return 'done'
                shown = self.gather_toast(names)
                if stale:
                    stale = shown
                elif settle.started():
                    if shown:
                        settle.reset()
                    if settle.reached() or settled.reached():
                        left = rows_alike(self.gather_rows(), tapped, on_row) if self.is_in_main() else []
                        if not left or len(left) < alike or taps >= self.GATHER_TAPS:
                            logger.info(f'Gathered {names}, last {self.gather_toast_text}')
                            return 'done'
                        # #65: a stone or a tree can take more than one tap on the JP client
                        logger.info(f'Gather {tapped}: dropped {self.gather_toast_text} and is still there, again')
                        gained = True
                        stale = shown
                        settle.clear()
                        settled.clear()
                        tapped, alike = left[0], len(left)
                        self.device.click(tapped.button)
                        taps += 1
                        retap.reset()
                        toast.reset()
                    continue
                elif shown:
                    if tapped.kind not in SWING_TOOLS:
                        logger.info(f'Gathered {names}')
                        return 'done'
                    # The drops follow
                    settle.start()
                    settled.start()
                    continue

            if not self.is_in_main():
                if self.ui_additional():
                    saw_popup = True
                    away.clear()
                    continue
                away.start()
                if away.reached() and (self.handle_ui_close() or self.handle_ui_back()):
                    logger.warning(f'Gather {stop}: a page is open that is not of the node, closed')
                    strayed = True
                continue
            away.clear()
            rows = self.gather_rows()
            row = node_row(rows, on_row, kind=kind)
            if row is None and kind == 'kibo_egg' and (retap.reached() and by_text if taps else appear.reached()):
                # Wild egg fallback: if the hand icon template is occluded by bright terrain/grass,
                # still match the 神秘的蛋 / 奇波蛋 row directly by OCR. Once a look, after the icon had its time: the
                # read takes 0.3 s and more, on every frame it was 174 reads for 32 nests on 12-22, none found an egg
                for res in OCR_EGG_ROW.detect_and_ocr(self.device.image):
                    # Without the icon only the whole name counts, 神秘的门 is near it
                    if any(fold(name) in fold(res.ocr_text) for name in names):
                        row = GatherRow(button=res.button, kind='pick', name=res.ocr_text)
                        by_text = True
                        break
            if row is not None:
                # The row goes away within a second of a tap that took
                if taps and not retap.reached():
                    continue
                if taps >= self.GATHER_TAPS:
                    logger.warning(f'Gather {row}: still there after {taps} taps')
                    return 'done' if gained else 'failed'
                stale = self.gather_toast(names)
                self.device.click(row.button)
                tapped = row
                alike = len(rows_alike(rows, row, on_row))
                taps += 1
                retap.reset()
                toast.reset()
                continue
            if taps:
                if toast.reached():
                    if gained:
                        logger.info(f'Gathered {names}, nothing more after {taps} taps')
                        return 'done'
                    if strayed:
                        return 'failed'
                    # The row went away with the tap and nothing was received: not counted, and nothing is left here
                    # (3 of 14 nests to 12-22, the others showed their egg 5 s after the tap)
                    logger.warning(f'Gather {stop}: {tapped} is gone, no reward seen, not counted')
                    return 'skip'
                continue
            if appear.reached():
                unknown = row_unknown(rows, kind)
                if unknown is not None:
                    logger.warning(f'Gather {stop}: {unknown} is no name of the game data, not {on_row}')
                    return 'failed'
                if looks < (self.GATHER_EGG_LOOKS if kind == 'kibo_egg' else self.GATHER_LOOKS):
                    looks += 1
                    if self.gather_look_again(stop, looks):
                        appear.reset()
                        continue
                logger.info(f'Gather {stop}: no row of {on_row}, rows: {[str(r) for r in rows]}, nothing there')
                return 'skip'
