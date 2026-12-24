"""
The interaction rows of the world HUD (SRC tasks/combat/interact.py:10 CombatInteract).

In range of something to interact with, the world HUD lists one light row each right of the character,
49 px apart around y 364: an icon and a text, 特殊兑换 / 激活星脉节点 / 奇波对决·燎焰 / 宝箱. A tap on a row does it.
The texts are the interactions of the game data, table world_interact (tasks/map/keywords WorldInteraction);
a talk row shows the name of the NPC instead of 对话, a gather row the name of the plant (tasks/gather/interact.py).

    from tasks.map.keywords import WorldInteraction_31           # 激活星脉节点
    class Explore(WorldInteract, ...):
        if self.interact_row(WorldInteraction_31) is not None:   # the ClickButton of the row, None if not in range
            ...
        if self.interact_until_gone(WorldInteraction_31):        # tapped until the row went away
            ...
"""
import re
import unicodedata

from alasio.base.timer import Timer
from alasio.logger import logger

from module.base.words import word_pattern
from module.ocr.ocr import Ocr
from tasks.base.ui import UI

# Column of the row texts, the list grows up and down from y 364
INTERACT_AREA = (735, 110, 1010, 620)
# Texts the HUD shows instead of the one of the interaction
HUD_TEXTS = {
    # The random chests of the field (chest/row.webp) and blueprint chests (puzzle_interact_1 / 9 / 23 - 27)
    '开启宝箱': ('宝箱', '木制宝箱', '铁质宝箱', '银质宝箱', '金质宝箱', '神圣宝箱', '暗黑宝箱', '打开宝箱'),
}


def loose(text):
    """
    Returns:
        str: Regex of a text whose punctuation the OCR may misread or drop, 奇波对决· -> 奇波对决.?
    """
    return ''.join('.?' if unicodedata.category(char).startswith('P') else re.escape(char) for char in text)


def hud_patterns(keyword):
    """
    What the HUD shows for an interaction besides its text: a name the game fills in for {0}
    (奇波对决·燎焰 for 奇波对决·{0}; another interaction's text is not a name: 奇波对决中心), and HUD_TEXTS.

    Args:
        keyword (Keyword): An interaction of world_interact

    Returns:
        list[str]: re.fullmatch patterns of OCR_MATCH
    """
    patterns = [word_pattern(text) for text in HUD_TEXTS.get(keyword.cn, ())]
    if '{0}' in keyword.cn:
        # The name has a letter at least, punctuation alone is none
        pattern = r'.*\w.*'.join(loose(part) for part in keyword.cn.split('{0}'))
        others = sorted({k.cn for k in type(keyword).instances.values()
                         if k.cn != keyword.cn and re.fullmatch(pattern, k.cn)})
        if others:
            pattern = f'(?!(?:{"|".join(re.escape(text) for text in others)})$){pattern}'
        patterns.append(pattern)
    return patterns


def interact_ocr(keywords):
    """
    Args:
        keywords (list[Keyword]): Interactions of world_interact

    Returns:
        Ocr: The OCR of the row column, its OCR_MATCH turns what the HUD shows into the texts of the keywords
    """
    ocr = Ocr(INTERACT_AREA, name='OCR_INTERACT')
    ocr.OCR_MATCH = {'cn': [(keyword, pattern) for keyword in keywords for pattern in hud_patterns(keyword)]}
    return ocr


class WorldInteract(UI):
    # Seconds, a scene the interaction plays has neither X nor return arrow
    INTERACT_AWAY = 6
    # Pages opened instead of the interaction before it counts as one that can not be done from here
    INTERACT_STRAYS = 2

    def interact_rows(self, keyword):
        """
        Args:
            keyword (Keyword | list[Keyword]): Interactions of world_interact

        Returns:
            list[OcrResultButton]: Their rows on screen from top to bottom, `.matched_keyword` the interaction

        Pages:
            in: page_main
        """
        keywords = list(keyword) if isinstance(keyword, (list, tuple)) else [keyword]
        classes = list(dict.fromkeys(type(k) for k in keywords))
        return interact_ocr(keywords).matched_ocr(self.device.image, classes, candidates=keywords)

    def interact_row(self, keyword):
        """
        Args:
            keyword (Keyword | list[Keyword]): Interactions of world_interact, e.g. WorldInteraction_1011

        Returns:
            ClickButton | None: The row of the interaction, None if it is not in range

        Pages:
            in: page_main
        """
        for row in self.interact_rows(keyword):
            return row.button
        return None

    def interact_until_gone(self, keyword, wait=3, taps=3, retap=2.5, settle=0):
        """
        Tap the row of an interaction until it goes away and the world HUD is back: a chest opened, a node
        activated. What the interaction plays meanwhile (rewards, a story) goes to ui_additional().
        An interaction that opens a page of its own (a shop, the duel) is tapped with interact_row() until that
        page shows instead (SRC tasks/combat/interact.py:21 combat_enter_from_map).

        Args:
            keyword (Keyword | list[Keyword]): Interactions of world_interact
            wait (int, float): Seconds the row may take to show, the list fills a moment after the character stops
            taps (int): Taps at most, a row still there after them can not be done from here
            retap (int, float): Seconds a row may stay after a tap before it is tapped again
            settle (int, float): Seconds the world HUD has to stay without the row after the tap (and 3
                screenshots), e.g. while an activation plays

        Returns:
            bool: True if the row was tapped and went away. False if it did not show within `wait`, or it stays

        Pages:
            in: page_main, near the interaction
            out: page_main
        """
        logger.info(f'Interact until gone: {keyword}')
        wait_timer = Timer(wait, count=3).start()
        retap_timer = Timer(retap)
        settle_timer = Timer(settle, count=2)
        # Off the world HUD without anything ui_additional() knows: the tap opened a page, a facility next to it
        away = Timer(self.INTERACT_AWAY, count=5)
        tapped = 0
        strays = 0
        closing = False
        for _ in self.loop():
            if not self.is_in_main():
                # The interaction plays, or its popups: rewards and story go to the standard handling
                settle_timer.clear()
                if self.ui_additional():
                    wait_timer.reset()
                    away.clear()
                    continue
                if not tapped and not closing and wait_timer.reached():
                    logger.warning(f'{keyword} aborted: not on page_main before first tap')
                    return False
                away.start()
                if tapped and away.reached() and (self.handle_ui_close() or self.handle_ui_back()):
                    logger.warning(f'{keyword}: a page is open that is not of it, closed')
                    closing = True
                continue
            away.clear()
            if closing:
                # That tap was not on the interaction: its row is there again in a moment, or it was never done
                closing = False
                strays += 1
                if strays >= self.INTERACT_STRAYS:
                    logger.warning(f'{keyword}: its row opens another page')
                    return False
                tapped = 0
                wait_timer.reset()

            row = self.interact_row(keyword)
            if row is not None:
                settle_timer.clear()
                if tapped and not retap_timer.reached():
                    continue
                if tapped >= taps:
                    logger.warning(f'{keyword} stays after {tapped} taps')
                    return False
                self.device.click(row)
                tapped += 1
                retap_timer.reset()
                continue

            if not tapped:
                if wait_timer.reached():
                    logger.info(f'No row of {keyword}')
                    return False
                continue
            settle_timer.start()
            if settle_timer.reached():
                logger.info(f'{keyword} done')
                return True
