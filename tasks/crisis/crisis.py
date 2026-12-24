import re
import unicodedata

import numpy as np
from alasio.base.image.imfile import crop
from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.crisis.page.asset import CRISIS_TIER_SELECTED
from module.base.button import ClickButton, get_button
from module.base.server_day import server_date
from module.ocr.ocr import BoxedResult, DigitCounter, Ocr
from tasks.base.page import page_crisis
from tasks.combat.combat import Combat
from tasks.combat.stage_route import StageRoute
from tasks.combat.tiers import TierMemory
from tasks.crisis.keywords import CrisisStage

# The tier column at the left, it scrolls
OCR_CRISIS_TIER = (20, 85, 100, 560)
# Stage rows of the selected tier
OCR_CRISIS_ROWS = (190, 140, 570, 616)
# Rows the page shows at once; a drag moves the list by about four, so that some rows are seen twice
ROWS_SHOWN = 8
# Drags in one direction at most, the end of the list is told by its last row
ROW_DRAGS = 5
# Title of the stage card on the right, the card is a bit tilted
OCR_CRISIS_TITLE = (800, 70, 1110, 160)
# 消耗： [ticket] 1 on the card
OCR_CRISIS_COST = (1152, 446, 1175, 477)
# Key counters at the top: 异辉晶钥石 (currency 412, surprise stages, x/5) on the left,
# 晶钥石 (currency 411, regular stages, x/10) on the right
OCR_TICKET = {
    'catalog': {412: (850, 22, 935, 53), 411: (1005, 22, 1100, 53)},
    'chest': {412: (1015, 30, 1075, 63), 411: (1165, 30, 1228, 63)},
}
TICKET_TOTAL = {412: 5, 411: 10}
# Mean difference of the channels in the disc of a row: grey is a stage never cleared
GRADE_SATURATION = 40
# Minutes to the next look for a surprise stage while its keys are left
SURPRISE_LOOK = 6 * 60
# Pixels from one tier of the column to the next
TIER_PITCH = 97
# From the numeral of the selected tier down to its badge
TIER_BADGE = 26
# A tier selected below this has its badge behind the dark corner of the page, it cannot be seen that it is selected
TIER_BOTTOM = 530
# Clicks on a tier that is not seen selected before it is given up
TIER_CLICKS = 5
# Drags of the column at most, it has two ends
TIER_DRAGS = 4
ROMAN = ['', 'I', 'II', 'III', 'IV', 'V', 'VI']


def normalize_tier(text):
    """
    The tier numerals come back as 'II', 'Ⅱ', 'Ⅲ', '1' ...
    """
    text = unicodedata.normalize('NFKC', text).replace(' ', '').upper()
    text = text.replace('1', 'I').replace('L', 'I').replace('|', 'I')
    return text if text in ROMAN[1:] else ''


def normalize_name(text):
    # Rows end with a dotted leader, OCR mixes full and half width marks
    return re.sub(r'[\s.。·…,，、!！]', '', text)


class Crisis(Combat):
    crisis_stage: CrisisStage = None
    # What was read stays valid while the page is open: the tiers and where they are, the rows at the start of the
    # list of the selected tier, and if that list stands still
    crisis_column: dict[str, BoxedResult] = {}
    crisis_places: dict[CrisisStage, BoxedResult] = {}
    crisis_rows_still = False

    @property
    def combat_dungeon(self):
        return self.crisis_stage.dungeon_id if self.crisis_stage else None

    @property
    def crisis_tier(self):
        return ROMAN[self.crisis_stage.difficulty]

    @property
    def crisis_currency(self):
        # (('currency', 411, 1),)
        return self.crisis_stage.cost[0][1]

    def crisis_tiers(self):
        """
        Returns:
            dict[str, BoxedResult]: Visible tiers and where they are
        """
        found = []
        for result in Ocr(OCR_CRISIS_TIER, name='CrisisTier').detect_and_ocr(self.device.image):
            tier = normalize_tier(result.ocr_text)
            if tier:
                # Where the column would begin with this tier here
                found.append((tier, result, result.center[1] - TIER_PITCH * ROMAN.index(tier)))
        if not found:
            return {}
        # The dots between two tiers are read as I, and IV as V: the tiers are evenly spaced, what does not fit the
        # others is none
        start = max((row[2] for row in found), key=lambda y: sum(abs(row[2] - y) < TIER_PITCH / 4 for row in found))
        return {tier: result for tier, result, y in found if abs(y - start) < TIER_PITCH / 4}

    def crisis_tier_selected(self, tiers=None):
        """
        The selected tier is a white disc with a thumbs-up level badge right under it. Detection OCR may not see its
        numeral and a single line reads IV as V, so it is told by its place among the others.

        Args:
            tiers (dict[str, BoxedResult]): crisis_tiers() of this screenshot, None to read them

        Returns:
            str | None:
        """
        if not self.appear(CRISIS_TIER_SELECTED):
            return None
        y = get_button(CRISIS_TIER_SELECTED).area[1] - TIER_BADGE
        if tiers is None:
            tiers = self.crisis_tiers()
        if tiers:
            start = sum(row.center[1] - TIER_PITCH * ROMAN.index(tier) for tier, row in tiers.items()) / len(tiers)
            index = round((y - start) / TIER_PITCH)
            if abs(y - start - index * TIER_PITCH) > TIER_PITCH / 8:
                # The column is not where it was read
                return None
            return ROMAN[index] if 0 < index < len(ROMAN) else None
        text = Ocr((28, y - 20, 92, y + 20), name='CrisisTierSelected').ocr_single_line(self.device.image)
        return normalize_tier(text) or None

    def crisis_tier_set(self, tier, skip_first_screenshot=True):
        """
        Pages:
            in: page_crisis
            out: page_crisis, tier selected
        """
        logger.hr('Crisis tier set', level=2)
        # One reading of the column is enough to click a tier and to see it selected by the place of its badge
        tiers = self.crisis_column
        click_timer = Timer(2, count=3)
        clicks = 0
        drags = 0
        lifts = 0
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=30):
            selected = self.crisis_tier_selected(tiers) if tiers else None
            if selected != tier:
                if clicks and not click_timer.reached():
                    continue
                if selected is None or clicks:
                    tiers = self.crisis_column = self.crisis_tiers()
                    selected = self.crisis_tier_selected(tiers)
            logger.attr('CrisisTier', selected)
            if selected == tier:
                return True
            if not tiers:
                # The page is still opening, a drag now would only move the column to its other end
                continue
            if tier in tiers and (tiers[tier].center[1] <= TIER_BOTTOM or lifts >= 2):
                if clicks >= TIER_CLICKS:
                    break
                self.device.click(ClickButton(tuple(int(v) for v in tiers[tier].box), name=f'CRISIS_TIER_{tier}'))
                click_timer.reset()
                clicks += 1
                self.crisis_places = {}
                self.crisis_rows_still = False
                continue
            # The column shows four or five of the six tiers
            if drags >= TIER_DRAGS:
                break
            visible = [ROMAN.index(t) for t in tiers] + ([ROMAN.index(selected)] if selected else [])
            if tier in tiers or ROMAN.index(tier) > max(visible):
                self.device.drag((60, 420), (60, 200), name='CRISIS_TIER_SWIPE')
            else:
                self.device.drag((60, 200), (60, 420), name='CRISIS_TIER_SWIPE')
            drags += 1
            lifts += tier in tiers
            self.wait_until_stable(ClickButton(OCR_CRISIS_TIER, name='CRISIS_TIERS'), timeout=Timer(3, count=6))
            tiers = {}
        if clicks:
            # The clicks given up here are not to stop the task at a later button
            self.device.click_record_remove(f'CRISIS_TIER_{tier}')
        logger.warning(f'Crisis tier {tier} not selected')
        return False

    def crisis_stage_set(self, stage, skip_first_screenshot=True):
        """
        Pages:
            in: page_crisis, tier selected
            out: page_crisis, stage selected
        """
        logger.hr('Crisis stage set', level=2)
        names = [normalize_name(n.strip()) for n in (stage.cn, stage.jp) if n]
        others = [other for other in CrisisStage.all() if other.difficulty == stage.difficulty]
        # The title changes with a click only
        title_timer = Timer(2, count=3).start()
        place = self.crisis_places.get(stage)
        clicked = False
        # To one end of the list, then to the other
        down, turned, drags, edge = True, False, 0, None
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=60):
            title = Ocr(OCR_CRISIS_TITLE, name='CrisisTitle').detect_and_ocr(self.device.image)
            if any(name in normalize_name(r.ocr_text) for r in title for name in names):
                logger.info(f'Stage selected: {stage.name}')
                return True
            if clicked and not title_timer.reached():
                continue
            clicked = False
            while not clicked:
                self.crisis_rows_wait()
                if place is None:
                    read = self.crisis_rows_read()
                    for row in read:
                        text = normalize_name(row.ocr_text)
                        if any(name in text or (len(text) >= 4 and text in name) for name in names):
                            place = row
                            break
                if place is not None:
                    self.device.click(ClickButton(place.box, name=f'CRISIS_STAGE_{stage.id}'))
                    title_timer.reset()
                    clicked = True
                    # Not selected by this click: the rows are read again
                    place = None
                    continue
                if not read:
                    self.crisis_rows_still = False
                    break
                if not drags and not turned and stage.kind == 'regular':
                    # The regular stages are in the order of their numbers
                    seen = [other for other in self.crisis_rows_match(read, others) if other.kind == 'regular']
                    down = not seen or any(other.id < stage.id for other in seen)
                last = normalize_name(read[-1 if down else 0].ocr_text)
                if last == edge or drags >= ROW_DRAGS:
                    if turned:
                        logger.warning(f'Stage {stage.cn} not in the list')
                        return False
                    down, turned, drags = not down, True, 0
                    last = normalize_name(read[-1 if down else 0].ocr_text)
                edge = last
                self.crisis_rows_drag(down=down)
                self.crisis_places = {}
                drags += 1
        logger.warning(f'Crisis stage {stage.name} not selected')
        return False

    def ticket_read(self, currency, where='catalog'):
        """
        Args:
            currency (int): 411 for 晶钥石, 412 for 异辉晶钥石
            where (str): catalog, chest

        Returns:
            int | None: Keys owned, None if not readable on this screenshot
        """
        area = OCR_TICKET[where].get(currency)
        if area is None:
            return None
        current, _, total = DigitCounter(area, name=f'Key{currency}').ocr_single_line(self.device.image)
        if total != TICKET_TOTAL[currency]:
            return None
        return current

    def ticket_get(self, where='catalog', currency=None, skip_first_screenshot=True):
        """
        Read a key counter, retrying for a moment while the page animates,
        and write it to the dashboard.

        Args:
            where (str): catalog, chest
            currency (int): Default to the currency of the stage to run

        Returns:
            int | None:
        """
        if currency is None:
            currency = self.crisis_currency
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=2):
            ticket = self.ticket_read(currency, where)
            if ticket is not None:
                logger.attr(f'CrisisKey{currency}', ticket)
                record = self.config.CrisisKey if currency == 411 else self.config.CrisisKeySurprise
                record.set(ticket, error='cap')
                return ticket
        logger.warning(f'Crisis key {currency} not readable')
        return None

    def combat_resource_get(self):
        return self.ticket_get('catalog')

    def combat_resource_get_chest(self):
        return self.ticket_get('chest')

    def crisis_rows_read(self):
        """
        Detection OCR leaves out every other row, so the rows are found by their dark text and read one by one.

        Returns:
            list[BoxedResult]: Rows of the list on this screenshot from the top
        """
        x1, y1, x2, y2 = OCR_CRISIS_ROWS
        # The first characters, the names have at least five
        dark = (self.device.image[y1:y2, x1 + 8:x1 + 110].max(axis=2) < 150).sum(axis=1) >= 2
        bands = []
        for y in np.flatnonzero(dark):
            if bands and y - bands[-1][1] <= 8:
                bands[-1][1] = y
            else:
                bands.append([y, y])
        boxes = []
        for top, bottom in bands:
            if bottom - top < 9:
                continue
            top, bottom = y1 + int(top), y1 + int(bottom)
            # The name ends where only the dots of the leader are left, they cost it its last character
            letters = (self.device.image[top:bottom + 1, x1:x2].max(axis=2) < 150).sum(axis=0) >= 4
            boxes.append((x1, top - 6, min(x1 + int(np.flatnonzero(letters)[-1]) + 8, x2), bottom + 7))
        if not boxes:
            return []
        texts = Ocr(OCR_CRISIS_ROWS, name='CrisisRows').ocr_multi_lines(
            [crop(self.device.image, box) for box in boxes])
        return [BoxedResult(box, text, score) for box, (text, score) in zip(boxes, texts)]

    def crisis_rows_drag(self, down=True):
        """
        Args:
            down (bool): Show the rows further down
        """
        p1, p2 = (400, 500), (400, 260)
        self.device.drag(*((p1, p2) if down else (p2, p1)), name='CRISIS_ROWS_SWIPE')
        self.crisis_rows_still = False

    def crisis_rows_wait(self):
        """
        After a drag, a click on a tier or the page opening the list moves, else it is where it was
        """
        if not self.crisis_rows_still:
            self.wait_until_stable(ClickButton(OCR_CRISIS_ROWS, name='CRISIS_ROWS'), timeout=Timer(3, count=6))
            self.crisis_rows_still = True

    @staticmethod
    def crisis_rows_match(read, stages):
        """
        Args:
            read (list[BoxedResult]): crisis_rows_read()
            stages (list[CrisisStage]):

        Returns:
            dict[CrisisStage, BoxedResult]: Stages whose whole name was read, and their row
        """
        found = {}
        for row in read:
            text = normalize_name(row.ocr_text)
            for stage in stages:
                if stage not in found and any(normalize_name(name) in text for name in (stage.cn, stage.jp) if name):
                    found[stage] = row
                    break
        return found

    def crisis_rows(self, tier):
        """
        Args:
            tier (int): The selected tier, 1 is I

        Returns:
            dict[CrisisStage, bool]: Stages of the list from the top, and if they were cleared (a grade in the disc
                at the left of the row, grey before the first clear)

        Pages:
            in: page_crisis, tier selected
        """
        stages = [stage for stage in CrisisStage.all() if stage.difficulty == tier]
        regular = [stage for stage in stages if stage.kind == 'regular']
        rows = {}
        drags = 0
        edge = None
        old_list = Timer(3, count=3).start()
        while 1:
            self.crisis_rows_wait()
            read = self.crisis_rows_read()
            places = self.crisis_rows_match(read, [stage for stage in stages if stage not in rows])
            for stage, row in places.items():
                y = row.center[1]
                disc = self.device.image[y - 8:y + 8, 164:180].astype(int)
                rows[stage] = float((disc.max(axis=2) - disc.min(axis=2)).mean()) > GRADE_SATURATION
            if not rows and not old_list.reached():
                # The tier is selected before its list is there
                self.crisis_rows_still = False
                continue
            if not drags:
                # The list is moved back to here
                self.crisis_places = places
            # A list that is not full is not dragged; at the end of one its last row stays the same
            last = normalize_name(read[-1].ocr_text) if read else None
            if len(read) < ROWS_SHOWN - 1 or last == edge or drags >= ROW_DRAGS or all(s in rows for s in regular):
                break
            edge = last
            self.crisis_rows_drag()
            drags += 1
        for _ in range(drags):
            self.crisis_rows_drag(down=False)
        missing = [stage.cn.strip() for stage in regular if stage not in rows]
        text = f'{ROMAN[tier]}: read {len(regular) - len(missing)} of {len(regular)}'
        if missing:
            logger.warning(f'Crisis stages of {text}, missing {missing}')
        else:
            logger.info(f'Crisis stages of {text}')
        logger.attr('CrisisRows', [f'{stage.cn.strip()} {"cleared" if done else "new"}'
                                   for stage, done in rows.items()])
        return rows

    def crisis_runs_auto(self, keys):
        """
        Crisis.KeyUse = auto: every key of the week is spent, one a day is kept for the daily and weekly quests. The 5
        keys of Monday are not added over 10, so the last day of the week spends the rest.

        Args:
            keys (int): 晶钥石 owned

        Returns:
            int: Runs to do today
        """
        days = 7 - server_date().weekday()
        runs = max(keys - (days - 1), 0)
        if not runs and keys and not self.config.CrisisRunsToday.Value:
            runs = 1
        logger.attr('CrisisRuns', f'{runs} of {keys} keys, {days} days left in the week')
        return runs

    def combat_reopen(self):
        self.ui_ensure(page_crisis)
        # The page is opened anew
        self.crisis_column, self.crisis_places, self.crisis_rows_still = {}, {}, False
        return self.crisis_tier_set(self.crisis_tier) and self.crisis_stage_set(self.crisis_stage)

    def crisis_fight(self, stage, tiers, key, limit):
        """
        Returns:
            bool: False once lost or nothing was done

        Pages:
            in: page_crisis, the tier of the stage selected
            out: page_crisis
        """
        self.crisis_stage = stage
        self.combat_defeated = False
        logger.attr('CrisisStage', f'{stage.name} {stage.cn.strip()}')
        if not self.crisis_stage_set(stage):
            return False
        try:
            done = self.combat(cost=stage.cost[0][2], limit=limit)
        finally:
            # A key is spent, whatever happens on the way back to the page (12-24, stuck there after the claim)
            if self.combat_claimed and stage.kind == 'regular':
                self.config.CrisisRunsToday.add(self.combat_claimed)
        if done:
            self.combat_call_quests()
        tiers.result(key, stage.difficulty, self)
        if self.combat_defeated:
            logger.warning(f'Lost the fight of {stage.cn}')
        self.ui_ensure(page_crisis)
        # The page was opened anew
        self.crisis_column, self.crisis_places, self.crisis_rows_still = {}, {}, False
        return bool(self.combat_claimed) and not self.combat_defeated

    def crisis_top(self):
        """
        Returns:
            int: The highest unlocked tier, 0 if none is read. The column shows a lock in place of the numeral of a
                locked tier, so it is never clicked.

        Pages:
            in: page_crisis
            out: page_crisis, the column at its end
        """
        top = 0
        still = 0
        settle = Timer(1, count=2)
        for _ in self.loop(timeout=20):
            column = self.crisis_tiers()
            tiers = [ROMAN.index(tier) for tier in column]
            selected = self.crisis_tier_selected(column)
            if selected:
                tiers.append(ROMAN.index(selected))
            if not settle.started():
                settle.start()
            if max(tiers, default=0) > top:
                top = max(tiers)
                still = 0
            if top == len(ROMAN) - 1 or still >= 2:
                self.crisis_column = column
                break
            if settle.reached():
                # Two drags without a higher one: the end of the column, or locks from here
                self.device.drag((60, 420), (60, 200), name='CRISIS_TIER_SWIPE')
                still += 1
                settle.reset()
        logger.attr('CrisisTop', ROMAN[top] or None)
        return top

    @staticmethod
    def crisis_first_clears(rows, tiers):
        """
        Args:
            rows (dict[CrisisStage, bool]): crisis_rows()
            tiers (TierMemory):

        Returns:
            list[CrisisStage]: Regular stages not cleared yet that were not lost and whose ways are proven, those with
                the fewest walks between their waves first
        """
        new = [stage for stage, won in rows.items()
               if stage.kind == 'regular' and not won and tiers.cap(f'crisis:{stage.name}') is None]
        left_out = [stage for stage in new if StageRoute.unproven(stage.dungeon_id)]
        if left_out:
            Crisis.crisis_left_out(left_out, tiers)
        # 12-23: 10601, 10501 and 10402 stalled on the way to their second wave, each closed its tier, and 10403 with
        # all of its waves at one place was won. The stages without a walk come first
        return sorted((stage for stage in new if stage not in left_out),
                      key=lambda stage: StageRoute.walks(stage.dungeon_id))

    @staticmethod
    def crisis_left_out(stages, tiers):
        """
        The daily report tells it too
        """
        names = [stage.cn.strip() for stage in stages]
        logger.info(f'Left out {names}: the way between the waves is not proven in a fight. To try one, choose it as '
                    f'Crisis.Stage')
        tiers.leave_unproven('crisis', names)

    def crisis_first_below(self, tier, tiers, done):
        """
        Crisis.LowerFirstClears: the stars of a stage are paid once, on the lower tiers too.

        Args:
            tier (int): Every first clear of this tier is done or was lost
            tiers (TierMemory): Remembers the tiers that are cleared as a whole, they are not opened again
            done (set[int]): Tiers looked at in this run without a stage to fight, updated

        Returns:
            list[CrisisStage]: Open first clears of the highest tier below that has some, selected on the page

        Pages:
            in: page_crisis
            out: page_crisis
        """
        for lower in range(tier - 1, 0, -1):
            regular = [stage for stage in CrisisStage.all() if stage.kind == 'regular' and stage.difficulty == lower]
            if lower in done or tiers.cleared('crisis', lower, len(regular)):
                continue
            if not self.crisis_tier_set(ROMAN[lower]):
                continue
            rows = self.crisis_rows(lower)
            new = self.crisis_first_clears(rows, tiers)
            if new:
                logger.info(f'First clears before repeats: {ROMAN[lower]} {[stage.cn.strip() for stage in new]}')
                return new
            done.add(lower)
            if all(rows.get(stage) for stage in regular):
                tiers.mark_cleared('crisis', lower, len(regular))
        return []

    def crisis_auto(self):
        """
        Crisis.Stage = auto: the highest tier that is open and was not lost by this team, a stage not cleared yet
        before the others (its stars are paid once), those of the lower tiers too with Crisis.LowerFirstClears, and
        the surprise stages while their keys last.

        Pages:
            in: page_crisis
            out: page_crisis

        Returns:
            bool: False if the keys or the tiers could not be read, look again
        """
        tiers = TierMemory(self.config)
        top = self.crisis_top()
        if not top:
            logger.warning('危机讨伐: no unlocked tier read, nothing is fought')
            return False
        # A counter that is not read is unknown, not 0
        surprise = self.ticket_get(currency=412) or 0
        if surprise:
            for tier in range(top, 0, -1):
                if not surprise:
                    break
                if not self.crisis_tier_set(ROMAN[tier]):
                    continue
                for stage in [stage for stage in self.crisis_rows(tier) if stage.kind == 'surprise']:
                    cap = tiers.cap('crisis_surprise')
                    if cap is not None and tier > cap or not tiers.fights_left('crisis_surprise'):
                        continue
                    self.crisis_fight(stage, tiers, 'crisis_surprise', limit=1)
                    surprise = self.ticket_get(currency=412) or 0
                    if not surprise or not self.crisis_tier_set(ROMAN[tier]):
                        break

        keys = self.ticket_get(currency=411)
        if keys is None:
            return False
        fixed = self.config.Crisis.KeyUse == 'fixed'
        if fixed:
            runs = self.config.Crisis.DailyRuns
            left = runs - self.config.CrisisRunsToday.Value if runs else keys
        else:
            left = self.crisis_runs_auto(keys)
        tier = top
        # Tiers below without an open first clear
        done = set()
        while left > 0 and tiers.fights_left('crisis'):
            cap = tiers.cap('crisis')
            if cap is not None:
                tier = min(tier, cap)
            if tier <= 0:
                logger.error('危机讨伐: every tier was lost, or has only stages whose way is not proven')
                break
            if not self.crisis_tier_set(ROMAN[tier]):
                tier -= 1
                continue
            rows = {stage: won for stage, won in self.crisis_rows(tier).items() if stage.kind == 'regular'}
            if not rows:
                logger.warning(f'No stage read on tier {ROMAN[tier]}')
                tier -= 1
                continue
            won_here = [stage for stage, won in rows.items() if won]
            if won_here:
                tiers.mark('crisis', tier)
            cleared = [stage for stage in won_here if not StageRoute.unproven(stage.dungeon_id)]
            new = self.crisis_first_clears(rows, tiers)
            if not new and cleared and self.config.Crisis.LowerFirstClears:
                new = self.crisis_first_below(tier, tiers, done)
                if not new and not self.crisis_tier_set(ROMAN[tier]):
                    break
            stages = new or cleared or [stage for stage in rows if not StageRoute.unproven(stage.dungeon_id)]
            if not stages:
                # A stall on the way pays nothing: the highest stage below whose way is proven
                if won_here:
                    self.crisis_left_out(won_here, tiers)
                tier -= 1
                continue
            stage = stages[0]
            before = self.config.CrisisRunsToday.Value
            # A first clear lost beside a stage the team won already rules out that stage, not the tier
            won = self.crisis_fight(stage, tiers, f'crisis:{stage.name}' if new and won_here else 'crisis',
                                    limit=1 if new else left)
            left -= self.config.CrisisRunsToday.Value - before
            if not won and not self.combat_defeated:
                # No key, or a chest not reached: not again and again
                break
        return True

    @alasio_task('Crisis')
    def run(self):
        auto = self.config.Crisis.Stage == 'auto'
        self.config.CrisisRunsToday.update()
        if auto:
            # Key counters are read for the regular stages by default
            self.crisis_stage = next(s for s in CrisisStage.all() if s.kind == 'regular')
        else:
            self.crisis_stage = CrisisStage.find(self.config.Crisis.Stage)
        logger.attr('CrisisStage', 'auto' if auto else self.crisis_stage.name)
        if not auto and StageRoute.unproven(self.crisis_stage.dungeon_id):
            logger.warning(f'危机讨伐「{self.crisis_stage.cn.strip()}」：几处敌人之间的路还没实战走通过，可能打不完 / '
                           f'the way between its waves is not proven in a fight yet, the stage may not be finished')
        if not auto and self.config.Crisis.KeyUse == 'fixed' and self.config.Crisis.DailyRuns:
            if self.config.Crisis.DailyRuns - self.config.CrisisRunsToday.Value <= 0:
                logger.info('Reached the runs of today')
                self.config.task_delay(server_update=True)
                return
        self.combat_leftover()
        self.ui_ensure(page_crisis)
        if auto:
            if not self.crisis_auto():
                self.config.task_delay(minute=60, server_update=True)
                return
            if self.config.CrisisKeySurprise.Value > 0:
                # A surprise stage opens while playing and stays for 8 hours: another look today
                self.config.task_delay(minute=SURPRISE_LOOK, server_update=True)
            else:
                self.config.task_delay(server_update=True)
            return

        if self.config.Crisis.KeyUse == 'fixed':
            limit = max(self.config.Crisis.DailyRuns - self.config.CrisisRunsToday.Value, 0)
        else:
            keys = self.ticket_get(currency=411)
            if keys is None:
                self.config.task_delay(minute=60, server_update=True)
                return
            limit = self.crisis_runs_auto(keys)
            if self.crisis_currency == 411 and not limit:
                self.config.task_delay(server_update=True)
                return
            if self.crisis_currency != 411:
                limit = 0
        if not self.crisis_tier_set(self.crisis_tier) or not self.crisis_stage_set(self.crisis_stage):
            logger.error(f'Crisis stage {self.crisis_stage.cn} not found, '
                         f'it may not be unlocked yet, please choose another one')
            # A surprise stage opens during the day, and a regular one may have been misread
            self.config.task_delay(minute=SURPRISE_LOOK, server_update=True)
            return
        cost = self.crisis_stage.cost[0][2]
        try:
            done = self.combat(cost=cost, limit=limit)
        finally:
            if self.combat_claimed:
                self.config.CrisisRunsToday.add(self.combat_claimed)
        if done:
            self.combat_call_quests()
        if self.combat_defeated:
            logger.error(f'Lost the fight of {self.crisis_stage.cn}, the team is not strong enough, '
                         f'please choose a stage of a lower tier')
        self.config.task_delay(server_update=True)
