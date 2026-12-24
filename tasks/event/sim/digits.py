"""
Numbers of the training sims, read by the shape of their digits: a run has thousands of them, the general OCR takes a
tenth of a second for each and more on a busy device.
"""
import os

import cv2
import numpy as np
from alasio.base.image.imfile import image_load
from alasio.ext.cache import cached_property

FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), '../../../assets/event/sim')
# A glyph is brought to this height, its width stays in proportion and is centred
GLYPH_HEIGHT, GLYPH_WIDTH = 20, 20
SCALE = 4
# Least likeness of a glyph to the one it is taken for, and its lead over the next one
GLYPH_LIKE = 0.80
GLYPH_LEAD = 0.04
# Between two numbers of a row at least, digits of one stand 3 px apart at most
GLYPH_GAP = 9


def cut_glyphs(crop, light, height):
    """
    Args:
        crop (np.ndarray): RGB image of a number
        light (bool): If it is lighter than what is behind it
        height (tuple[int, int]): Least and largest height of a digit in it

    Returns:
        list[tuple[int, int, np.ndarray]]: x and width of the glyphs left to right, and their shape, None for
            what cannot be a digit
    """
    gray = crop.min(axis=2) if light else 255 - crop.min(axis=2)
    gray = cv2.resize(gray, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_CUBIC)
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=4)
    out = []
    for x, y, w, h, area in stats[1:]:
        if h < height[0] * SCALE or area < 3 * SCALE * SCALE:
            continue
        if x == 0 or y == 0 or x + w == mask.shape[1] or y + h == mask.shape[0] or h > height[1] * SCALE:
            # Something behind the number, it may have taken a digit in
            out.append((x / SCALE, w / SCALE, None))
            continue
        width = max(1, round(w * GLYPH_HEIGHT / h))
        glyph = cv2.resize(gray[y:y + h, x:x + w], (width, GLYPH_HEIGHT), interpolation=cv2.INTER_AREA)
        glyph = glyph.astype(np.float32)
        glyph = (glyph - glyph.min()) / max(float(glyph.max() - glyph.min()), 1.)
        if width > GLYPH_WIDTH:
            glyph = cv2.resize(glyph, (GLYPH_WIDTH, GLYPH_HEIGHT), interpolation=cv2.INTER_AREA)
            width = GLYPH_WIDTH
        cell = np.zeros((GLYPH_HEIGHT, GLYPH_WIDTH), np.float32)
        left = (GLYPH_WIDTH - width) // 2
        cell[:, left:left + width] = glyph
        out.append((x / SCALE, w / SCALE, cell))
    return sorted(out, key=lambda row: row[0])


class SimDigits:
    def __init__(self, file, glyphs):
        """
        Args:
            file (str): In assets/event/sim/digits, the glyphs side by side
            glyphs (str): Their characters. ? are shapes that are none
        """
        self.file = file
        self.glyphs = glyphs

    @cached_property
    def templates(self):
        strip = image_load(os.path.join(FOLDER, 'digits', self.file))[:, :, 0].astype(np.float32)
        rows = [strip[:, i * GLYPH_WIDTH:(i + 1) * GLYPH_WIDTH].ravel() for i in range(len(self.glyphs))]
        rows = np.stack([row - row.mean() for row in rows])
        return rows / np.linalg.norm(rows, axis=1, keepdims=True)

    def name(self, glyph):
        """
        Returns:
            str: '?' if it is none of them for sure, '|' for what cannot be one
        """
        if glyph is None:
            return '|'
        vector = glyph.ravel() - glyph.mean()
        likes = self.templates @ (vector / max(float(np.linalg.norm(vector)), 1e-6))
        best = {}
        for char, like in zip(self.glyphs, likes):
            best[char] = max(best.get(char, -1.), float(like))
        first, second = sorted(best, key=best.get, reverse=True)[:2]
        return first if best[first] >= GLYPH_LIKE and best[first] - best[second] >= GLYPH_LEAD else '?'

    def read(self, image, area, light=True, height=(8, 18)):
        """
        Args:
            image (np.ndarray): Screenshot
            area (tuple): Around one line of numbers
            light (bool): If they are lighter than what is behind them
            height (tuple[int, int]): Least and largest height of a digit

        Returns:
            str: What stands there with a space at each gap, '?' for a glyph that is not known, '|' for
                something behind the number that goes on outside of the area
        """
        left, up, right, low = area
        text, end = '', None
        for x, width, glyph in cut_glyphs(image[up:low, left:right], light, height):
            if end is not None and x - end > GLYPH_GAP:
                text += ' '
            text += self.name(glyph)
            end = x + width
        return text


# Several of a digit: they are drawn thin or bold, and half a pixel aside
SIM_DIGITS = SimDigits(
    'glyphs.webp', '101LV2/00+0230583/36686/4YS417309?279x2??459??/096/524???48%74xV??5??0208?793?/??/?49L')
# The large number of the days left: a thin font in 花会, a brush in 刃鸣. No phase is longer than 5 days
SIM_DAY_DIGITS = SimDigits('days.webp', '12345123451234512345')
