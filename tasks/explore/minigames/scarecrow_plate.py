"""Pale wild nameplates over the wheat and the meadow, below the similarity of the ordinary plate search."""
import numpy as np

from tasks.kibo.plate import kibo_plates


def _written(image, plate):
    """
    A white card and a level beside it. Nine recorded frames of a Lv.51 小岩蹄 at 20354 (12-14 08:21): 17-36 card and
    12-47 level pixels. Bare wheat scored the same similarity (.52-.64) with 0 card and 0-3 level pixels, a flash
    had one of the two (20393 12-14 22:02). Until 12-22 one bright pixel was enough here, and the visit ended silently.
    """
    x, y = plate.icon
    card = image[y-5:y+6, x-5:x+6]
    level = image[y-8:y+9, x-58:x-9]
    return (np.count_nonzero(card.min(axis=2) > 165) >= 10
            and np.count_nonzero(level.min(axis=2) > 165) >= 8)


def wheat_plates(image):
    """PL20354. 08:21:32-40: the plate crossed (574,345) to (477,333) at .525-.747."""
    return [p for p in kibo_plates(image, area=(452, 300, 608, 372), similarity=.52) if _written(image, p)]


def meadow_plates(image):
    """PL20393. 15:06:10-12: x=998/1019/1042 scored .686/.660/.711, the wheat washed out the cyan ring."""
    return [p for p in kibo_plates(image, area=(960, 208, 1082, 274), similarity=.6) if _written(image, p)]
