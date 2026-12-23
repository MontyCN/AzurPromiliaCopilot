"""
The bar of a boss at the top of the screen, on real frames: only the strip with the bar is kept, 36 of them in
collection/combat/boss_bars.webp. The lengths were read off the frames by eye.
"""
import os

import cv2
import numpy as np
import pytest

from alasio.base.image.imfile import image_load
from tasks.combat.boss_catch import (
    BOSS_HP_BAR,
    BOSS_HP_WIDTH,
    boss_active_layer_ratio,
    boss_bar,
    boss_catch_hp_ratio,
    boss_hp_ratio,
)
from tasks.world.keywords import WorldBoss

SHEET = os.path.join(os.path.dirname(__file__), '..', '..', 'collection', 'combat', 'boss_bars.webp')
STRIP_AT = (424, 24)
STRIP_W, STRIP_H, ROWS = 432, 38, 18

# (row of the sheet, bar shown, bars left)
READ = [
    # 阿玛尔蒂亚 12-22, 「3|7」: sky, clouds, snow and trees behind the empty part, first of two bars
    (0, 0.80, 2), (1, 0.59, 2), (2, 0.195, 2), (3, 0.09, 2), (4, 0.045, 2), (5, 0., 2),
    # Its last bar, with the card mark; the text of a buff over the end
    (6, 0.98, 1), (7, 0.94, 1),
    # First again: damage numbers and a hit that shakes the bar, the white rest of a hit, evening clouds
    (8, 0.775, 2), (9, 0.505, 2), (10, 0.117, 2),
    (11, 0.935, 1), (12, 0.757, 1),
    # 森彩灵蝶, 「1|1」: a big hit leaves white behind the fill; a pink scene; a brush stroke behind its end
    (13, 0.165, 2), (14, 0.64, 2), (15, 0.06, 1), (16, 0.25, 1),
    # 巨刺凶鸟 under a white sky
    (26, 0.515, 1), (27, 0.143, 2),
    # JP: フレイムラーガ
    (30, 0.697, 2), (31, 0.815, 1), (32, 0.743, 1), (33, 0.713, 1),
]
# A shield lies over the bar: cracks all over it, the HP below ends where it gets darker
SHIELD = [(17, 0.498, 1), (18, 0.966, 2)]
# The bar slides in, brush strokes or a flash over it
UNREAD = [19, 20, 21, 22, 23, 24, 28, 29]
# The squad page, the result of a fight
OTHER = [34, 35]


def strip(i):
    x, y = i // ROWS * STRIP_W, i % ROWS * STRIP_H
    image = np.zeros((720, 1280, 3), np.uint8)
    x0, y0 = STRIP_AT
    image[y0:y0 + STRIP_H, x0:x0 + STRIP_W] = image_load(SHEET)[y:y + STRIP_H, x:x + STRIP_W]
    return image


@pytest.mark.parametrize('i, ratio, lives', READ + SHIELD)
def test_read(i, ratio, lives):
    image = strip(i)
    bar = boss_bar(image)
    assert bar.ratio == pytest.approx(ratio, abs=0.01)
    assert bar.lives == lives and bar.shield == (i in (17, 18))
    assert boss_active_layer_ratio(image) == bar.ratio
    # What the catch HP is compared with: never the first of two bars, however short it is
    assert boss_hp_ratio(image) == (1. if lives == 2 else bar.ratio)


@pytest.mark.parametrize('i', UNREAD)
def test_unread_is_no_value(i):
    bar = boss_bar(strip(i))
    assert bar is not None and bar.ratio is None


def test_dots_covered():
    # An effect over the right dot: how long the bar is can be told, which one it is not
    bar = boss_bar(strip(25))
    assert bar.ratio == pytest.approx(0.345, abs=0.01) and bar.lives == 0 and bar.last is None


@pytest.mark.parametrize('i', OTHER)
def test_no_bar(i):
    image = strip(i)
    assert boss_bar(image) is None and boss_hp_ratio(image) is None and boss_active_layer_ratio(image) is None


def test_no_frame():
    assert boss_bar(None) is None
    assert boss_bar(np.zeros((40, 40, 3), np.uint8)) is None


ELITE = os.path.join(os.path.dirname(SHEET), 'field_elite.webp')


def card_mark(image):
    """
    Returns:
        tuple[float, float]: (similarity, middle of the card mark as a share of the bar)
    """
    card = image_load(ELITE)[38:62, 546:567]
    row = image[34:62, BOSS_HP_BAR[0]:BOSS_HP_BAR[2] + 1]
    _, similarity, _, (x, _) = cv2.minMaxLoc(cv2.matchTemplate(row, card, cv2.TM_CCOEFF_NORMED))
    return similarity, (x + card.shape[1] / 2) / BOSS_HP_WIDTH


@pytest.mark.parametrize('name, i', [
    ('幻域兽·阿玛尔蒂亚', 6), ('幻域兽·阿玛尔蒂亚', 7), ('幻域兽·阿玛尔蒂亚', 11), ('幻域兽·阿玛尔蒂亚', 12),
    ('森彩灵蝶', 17), ('钻山蜥', None),
])
def test_catch_hp_is_at_the_card_mark(name, i):
    similarity, at = card_mark(image_load(ELITE) if i is None else strip(i))
    assert similarity > 0.8
    assert boss_catch_hp_ratio(WorldBoss.find(name)) == pytest.approx(at, abs=0.015)


@pytest.mark.parametrize('i', [0, 9, 14, 18, 16, 31, 33])
def test_no_card_mark(i):
    # On the first of two bars, on the last below the mark, and in an event stage, where nothing can be caught
    assert card_mark(strip(i))[0] < 0.5
