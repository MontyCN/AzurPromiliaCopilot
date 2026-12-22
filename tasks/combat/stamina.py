import re

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.combat.prepare.asset import CHEST_STAMINA_ICON, STAMINA_ICON
from module.base.button import ClickButton, get_button
from module.ocr.ocr import DigitCounter, Ocr
from tasks.base.ui import UI

STAMINA_TOTAL = 300
# Stamina regenerates 1 point per 6 minutes
STAMINA_MINUTES = 6

# The cost sentence of the chest popup: 可能获得的奖励如下(获取宝箱需要消耗 [icon] 30)
OCR_CHEST_COST = (309, 238, 678, 264)
# Multiplier dropdown on daily commission chest popup: [消耗 1 倍领取 v]
# Absent on Weekly boss chests (collection/weekly/chest.webp)
CHEST_MULTI_AREA = (796, 232, 968, 268)
# Inset inside the rounded pill so random taps never hit the border (live: y=235 missed, y=255 hit)
CHEST_MULTI_BUTTON = ClickButton((815, 240, 955, 262), name='CHEST_MULTI_DROPDOWN')
# Dropdown option list below (primary) or above (fallback) CHEST_MULTI_AREA
CHEST_MULTI_OPTIONS_AREA = (785, 268, 980, 460)
CHEST_MULTI_OPTIONS_ABOVE = (785, 100, 980, 234)
CHEST_MULTI_MAX = 3


def parse_chest_multiplier(text):
    """
    Parse multiplier N (1..3) from OCR text such as '消耗1倍领取', '消耗 2 倍领取', or '3倍领取'.

    Returns:
        int | None: Multiplier in 1..CHEST_MULTI_MAX, or None if not a multiplier label
    """
    if not text:
        return None
    cleaned = text.replace(' ', '')
    cleaned = re.sub(r'(?<=消耗)[lI](?=倍)', '1', cleaned)
    res = re.search(r'消耗(\d+)倍|(?<!\d)(\d+)倍领取?', cleaned)
    if not res:
        return None
    val = int(res.group(1) or res.group(2))
    return val if 1 <= val <= CHEST_MULTI_MAX else None


class StaminaCounter(DigitCounter):
    def after_process(self, result):
        result = super().after_process(result)
        # The drop icon may be read into the text, the counter is what is after it
        result = result.replace(' ', '')
        # The slash read as a 1 on the chest popup: '991300' for 99/300
        if '/' not in result and result.endswith(f'1{STAMINA_TOTAL}') and len(result) > 4:
            result = f'{result[:-4]}/{STAMINA_TOTAL}'
        return result


class CombatStamina(UI):
    """
    Stamina (原初之流), the "N/300" right of a drop icon at the top right.
    The text is right-aligned, so the icon moves with the digit count:
    find the icon first, then read what is right of it.
    """

    def _stamina_read(self, icon, right, top, bottom):
        if not self.appear(icon):
            return None
        area = get_button(icon).area
        ocr = StaminaCounter((area[2] + 1, top, right, bottom), name='Stamina')
        current, _, total = ocr.ocr_single_line(self.device.image)
        if total != STAMINA_TOTAL:
            return None
        return current

    def stamina_read_top(self):
        """
        Pages:
            in: a catalog or the setup page

        Returns:
            int | None: Stamina, None if not readable on this screenshot
        """
        return self._stamina_read(STAMINA_ICON, right=1160, top=21, bottom=53)

    def stamina_read_chest(self):
        """
        Pages:
            in: chest popup

        Returns:
            int | None:
        """
        return self._stamina_read(CHEST_STAMINA_ICON, right=1228, top=32, bottom=62)

    def stamina_get(self, chest=False, skip_first_screenshot=True):
        """
        Read the stamina, retrying for a moment while the page animates,
        and write it to the dashboard.

        Returns:
            int | None: None if it was not readable
        """
        timeout = Timer(2, count=4).start()
        for _ in self.loop(skip_first=skip_first_screenshot):
            stamina = self.stamina_read_chest() if chest else self.stamina_read_top()
            if stamina is not None:
                logger.attr('Stamina', stamina)
                self.config.Stamina.set(stamina, error='cap')
                return stamina
            if timeout.reached():
                logger.warning('Stamina not readable')
                return None
        return None

    def chest_cost_area(self):
        """
        Returns:
            tuple[int, int, int, int]: Where the chest popup says its price
        """
        return OCR_CHEST_COST

    def chest_get_cost(self, default):
        """
        Read the cost of the chest from 可能获得的奖励如下(获取宝箱需要消耗 30)

        Args:
            default (int): The cost known from the catalog, used if OCR fails

        Returns:
            int:
        """
        text = Ocr(self.chest_cost_area(), name='ChestCost').ocr_single_line(self.device.image)
        res = re.search(r'(?:消耗|獲得には)\D*(\d+)', text.replace(' ', ''))
        if res:
            cost = int(res.group(1))
            # The inline icon may be read as a leading 6, e.g. "630"
            if default and cost != default and str(cost).endswith(str(default)):
                cost = default
            if 0 < cost <= 300:
                return cost
        logger.warning(f'Chest cost not readable from {text!r}, assume {default}')
        return default

    def chest_get_multiplier(self):
        """
        Read the selected chest claim multiplier from [消耗 N 倍领取 v].

        Pages:
            in: chest popup

        Returns:
            int | None: Multiplier in 1..3, or None if no multiplier selector exists (e.g. Weekly boss chest)
        """
        text = Ocr(CHEST_MULTI_AREA, name='ChestMultiplier').ocr_single_line(self.device.image)
        return parse_chest_multiplier(text)

    def chest_find_multiplier_option(self, target):
        """
        Locate the dropdown option matching `消耗 {target} 倍领取` via OCR below (or above) CHEST_MULTI_AREA.

        Args:
            target (int): Desired multiplier (1..3)

        Returns:
            ClickButton | None: Clickable button of the matching option, None if not visible
        """
        for area in (CHEST_MULTI_OPTIONS_AREA, CHEST_MULTI_OPTIONS_ABOVE):
            results = Ocr(area, name='ChestMultiplierOptions').detect_and_ocr(self.device.image)
            for result in results:
                if parse_chest_multiplier(result.ocr_text) == target:
                    return result.button
        return None

    def chest_set_multiplier(self, target, skip_first_screenshot=True):
        """
        Select the claim multiplier on the chest popup dropdown [消耗 N 倍领取 v].
        Returns immediately without clicking if no selector exists or the selector already shows `target`.

        Args:
            target (int): Desired multiplier (1..3)
            skip_first_screenshot (bool):

        Pages:
            in: chest popup

        Returns:
            int | None: Actual multiplier shown on screen after selection, or None if selector is absent
        """
        target = max(1, min(int(target), CHEST_MULTI_MAX))
        current = self.chest_get_multiplier()
        if current is None or current == target:
            return current

        logger.info(f'Chest multiplier: {current}x -> {target}x')
        open_timer = Timer(2)
        option_timer = Timer(1.5)
        opened = False
        first = True
        for _ in self.loop(skip_first=skip_first_screenshot, timeout=10):
            if first:
                first = False
            else:
                read = self.chest_get_multiplier()
                if read is not None:
                    current = read
                    if read == target:
                        logger.attr('ChestMultiplier', read)
                        return read
            if opened:
                option = self.chest_find_multiplier_option(target)
                if option is not None:
                    if option_timer.reached():
                        self.device.click(option)
                        option_timer.reset()
                    continue
            if open_timer.reached():
                self.device.click(CHEST_MULTI_BUTTON)
                open_timer.reset()
                opened = True
                continue

        actual = self.chest_get_multiplier()
        logger.warning(f'Chest multiplier {target}x not confirmed, actual={actual}')
        return actual if actual is not None else current
