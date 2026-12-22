"""
奇波星结进度: the first LIMIT star-link catches of a species each pay 星识经验 (pet.json iconographyreportreward,
100 for the first, 50 for the others), credited by the game itself at the catch. Where the screen shows the count:

- star-link mode, right of the crosshair while a kibo is locked: a card icon and 「3/5」 on a blue banner with a line
  under it as long as the count, on a gold banner without the line once all are done (lock_progress);
- the codex page of a species (tasks/codex/detail.py);
- the notice on the world HUD after the catch, 奇波星结进度 3/5 +50.

Read by the colour of the banner and the length of the line: the same in every language, no OCR.
"""
import cv2
import numpy as np

# Star-link catches of a species that pay exp, and what they pay (pet.json iconographyreporttimes / ...reward)
LIMIT = 5
EXP = (100, 50, 50, 50, 50)

# A strip of the banner between the icon and the digits, at the two places the banner has: 14 px higher and 6 px more to
# the left when a third bonus line shows below it (累积星结加成)
STRIPS = ((746, 320, 756, 335), (740, 308, 750, 321))
# Share of the strip in the colour of the banner: solid at full opacity, none while it fades
STRIP_SHARE = 0.9
# Bottom line of the blue banner at the two places: (its row, a row of the banner above it, x where the line of no
# catch would end), one catch is LINE_STEP longer. The banner is translucent, only the step in green against the row
# above tells the line (live 12-21: over a pink sky the line reads (90, 176, 219), over the dark (47, 197, 237))
LINES = ((338, 336, 736), (325, 323, 730))
LINE_STEP = 30.5
LINE_GREEN = 12


def lock_progress(image):
    """
    Args:
        image (np.ndarray): Screenshot of star-link mode

    Returns:
        int | None: Star-link catches of the locked species so far, 0 to LIMIT; None if no banner shows or it fades
    """
    for (x1, y1, x2, y2), (y, above, zero) in zip(STRIPS, LINES):
        hue, sat, val = cv2.split(cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_RGB2HSV))
        if ((hue >= 14) & (hue <= 24) & (sat > 130) & (val > 170)).mean() >= STRIP_SHARE:
            return LIMIT
        if ((hue >= 94) & (hue <= 107) & (sat > 140) & (val > 150)).mean() >= STRIP_SHARE:
            return _line_count(image, y, above, zero)
    return None


def _line_count(image, y, above, zero):
    """
    Returns:
        int: Catches the line under the blue banner stands for, 0 without a line
    """
    green = image[:, zero:zero + int(LIMIT * LINE_STEP), 1].astype(np.int16)
    line = green[y] - green[above] > LINE_GREEN
    count = 0
    for k in range(1, LIMIT):
        # The last LINE_STEP of the line of k catches
        part = line[int((k - 1) * LINE_STEP) + 8:int(k * LINE_STEP) - 6]
        if part.mean() < 0.6:
            break
        count = k
    return count
