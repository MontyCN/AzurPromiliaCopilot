"""
The detail pages of 星临图志: one page a species, with the cards of the codex as a strip under it.

The bar at the bottom right tells the star-link catches that still pay: 星结成功可获取 X50 还可获取4次数奖励 (100 for
the first catch, 50 for the next four), or 星结奖励已全部领取完成 with a green check. codex_stars_read() reads it for
many species in one go: the strip follows a drag pixel by pixel, the next card is found by its label.
"""
import re

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.codex.asset import CODEX_STAR_DONE, CODEX_STRIP_NO
from assets.kibo_skill.asset import CODEX_DETAIL_CHECK
from module.base.button import ClickButton
from module.ocr.ocr import Ocr
from tasks.base.page import MENU_CLOSE, page_codex, page_menu
from tasks.codex.codex import CARDS_PER_PAGE, KiboCodexUI, card_origin
from tasks.codex.keywords import CodexEntry
from tasks.kibo.catch_record import KiboCatchRecord
from tasks.kibo.progress import EXP, LIMIT

# Cards of the codex, still once they stopped sliding in
CODEX_CARDS = ClickButton((60, 140, 1220, 580), name='CODEX_CARDS')
OCR_DETAIL_LABEL = Ocr((30, 100, 135, 140), name='OCR_CODEX_DETAIL_LABEL')
OCR_STAR_BAR = Ocr((905, 504, 1216, 530), name='OCR_CODEX_STAR_BAR')
# The strip: cards 138 px apart, a label is ~80 px wide, only labels fully on it are read
STRIP_PITCH = 138
STRIP_LABEL_MAX_X = 940
STRIP_CARD_Y = (625, 665)
# A drag of five cards, one of the six on the strip stays
STRIP_DRAG = ((900, 645), (900 - 5 * STRIP_PITCH, 645))


def parse_star_bar(text):
    """
    '星结成功可获取 X50 还可获取4次数奖励', JP '星絆成功ポーナスX50 残りあと3回'

    Returns:
        int | None: Catches done, None if the two numbers do not fit together
    """
    numbers = [int(n) for n in re.findall(r'\d+', str(text))]
    if len(numbers) != 2:
        return None
    exp, left = numbers
    done = LIMIT - left
    if not 0 <= done < LIMIT or EXP[done] != exp:
        return None
    return done


class KiboCodexDetailUI(KiboCodexUI):
    def codex_detail_close(self):
        """
        Pages:
            in: page_codex, a detail page or the cards
            out: page_codex, the cards
        """
        for _ in self.loop(skip_first=False, timeout=15):
            if not self.appear(CODEX_DETAIL_CHECK) and self.ui_page_appear(page_codex):
                return True
            if self.appear(CODEX_DETAIL_CHECK):
                self.click_interval(MENU_CLOSE, interval=2)
                continue
        return False

    def codex_detail_open(self, entry):
        """
        Open the detail page of a codex card: the cards page by page to its page, then the card.

        Returns:
            bool: If its detail page shows

        Pages:
            in: any
            out: the detail page of `entry`
        """
        if self.ui_page_appear(page_codex):
            self.codex_detail_close()
        else:
            self.ui_ensure(page_codex)
        # the cards slide in
        self.wait_until_stable(CODEX_CARDS)
        first = self.codex_label(0)
        if first is None or first.order > entry.order:
            # the codex opens on its first page
            self.ui_goto(page_menu)
            self.ui_goto(page_codex)
            self.wait_until_stable(CODEX_CARDS)
            first = self.codex_label(0)
        for _ in range(len(CodexEntry.instances) // CARDS_PER_PAGE + 2):
            if first is None:
                return False
            if entry.order - first.order < CARDS_PER_PAGE:
                break
            if not self.codex_page_next(first):
                return False
            first = self.codex_label(0)
        slot = entry.order - first.order
        if not 0 <= slot < CARDS_PER_PAGE:
            return False
        x, y = card_origin(slot)
        card = ClickButton((x + 20, y + 40, x + 120, y + 140), name=f'CODEX_CARD_{slot}')
        for _ in self.loop(timeout=10):
            if self.appear(CODEX_DETAIL_CHECK):
                shown = self.codex_detail_entry()
                if shown is entry:
                    return True
                if shown is not None:
                    logger.warning(f'Codex shows {shown.label}, not {entry.label}')
                    return False
                continue
            self.click_interval(card, interval=3)
        return False

    def codex_detail_entry(self):
        """
        Returns:
            CodexEntry | None: The species of the detail page on screen
        """
        return CodexEntry.find_label(OCR_DETAIL_LABEL.ocr_single_line(self.device.image))

    def codex_star_count(self):
        """
        Returns:
            int | None: Star-link catches the detail page on screen tells, 0 to LIMIT

        Pages:
            in: a detail page of the codex
        """
        if self.appear(CODEX_STAR_DONE):
            return LIMIT
        return parse_star_bar(OCR_STAR_BAR.ocr_single_line(self.device.image))

    def codex_strip(self):
        """
        Returns:
            dict[int, int]: Codex order -> x of the label of every card fully on the strip

        Pages:
            in: a detail page of the codex
        """
        xs = sorted(b.area[0] for b in self.match_multi(CODEX_STRIP_NO, search=None))
        xs = [x for x in xs if x <= STRIP_LABEL_MAX_X]
        if not xs:
            return {}
        # The cards are in the order of the codex: one label places them all, a second one confirms it
        for index in (0, 1):
            if index >= len(xs):
                break
            area = (xs[index] - 3, 573, xs[index] + 80, 603)
            entry = CodexEntry.find_label(Ocr(area, name='OCR_CODEX_STRIP').ocr_single_line(self.device.image))
            if entry is not None:
                return {entry.order + round((x - xs[index]) / STRIP_PITCH): x for x in xs}
        return {}

    def codex_strip_goto(self, entry):
        """
        From a detail page to the detail page of a later card, on the strip.

        Returns:
            bool: If it shows

        Pages:
            in: a detail page of the codex
            out: the detail page of `entry`
        """
        clicked = False
        retry = Timer(2, count=3)
        for _ in self.loop(skip_first=False, timeout=60):
            if clicked and self.codex_detail_entry() is entry:
                self.device.click_record_clear()
                return True
            if clicked and not retry.reached():
                continue
            strip = self.codex_strip()
            if not strip:
                continue
            x = strip.get(entry.order)
            if x is not None:
                self.device.click(ClickButton((x + 15, STRIP_CARD_Y[0], x + 55, STRIP_CARD_Y[1]),
                                              name='CODEX_STRIP_CARD'))
                retry.reset()
                clicked = True
                continue
            clicked = False
            start, end = STRIP_DRAG
            if entry.order < min(strip):
                start, end = end, start
            self.device.drag(start, end, point_random=(-3, -3, 3, 3), name='CODEX_STRIP_DRAG')
            self.device.click_record_clear()
        logger.warning(f'{entry.label} {entry.cn}: not reached on the strip')
        return False

    def codex_stars_read(self, species, limit=None):
        """
        Read the star-link catches of species from their codex pages into KiboCatchRecord.

        Args:
            species (iterable[int]): KiboSpecies ids
            limit (Timer | None): Stop once reached; what was read is kept

        Returns:
            int: Species read

        Pages:
            in: any
            out: page_codex
        """
        record = KiboCatchRecord.for_config(self.config)
        wanted = {int(s) for s in species}
        entries = [e for e in CodexEntry.ordered() if e.species in wanted]
        logger.hr(f'Codex star-link counts of {len(entries)} species', level=2)
        done = 0
        on_detail = False
        for entry in entries:
            if limit is not None and limit.reached():
                logger.info('Codex star-link counts: time is up')
                break
            on_detail = self.codex_strip_goto(entry) if on_detail else self.codex_detail_open(entry)
            if not on_detail:
                continue
            count = self._codex_star_count_stable()
            if count is None:
                logger.warning(f'{entry.label} {entry.cn}: star-link count not read')
                continue
            logger.attr('CodexStar', f'{entry.label} {entry.cn} {count}/{LIMIT}')
            record.set(entry.species, count)
            done += 1
            if done % 20 == 0:
                record.save()
        else:
            if done == len(entries):
                record.finish_read()
        record.save()
        self.codex_detail_close()
        return done

    def _codex_star_count_stable(self):
        """The count once two frames in a row agree: the bar changes a moment after the name of the species"""
        last = None
        for _ in self.loop(skip_first=False, timeout=6):
            count = self.codex_star_count()
            if count is not None and count == last:
                return count
            last = count
        return None
