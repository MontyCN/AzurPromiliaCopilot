"""
Special kibo (异色 / 闪光 / 星彩 / 珍迹): how one is told on the screen, and the record of each one the kibo farm
saw or caught and of each one hatched.

The game names a special kibo by its own name: pet.nameSp「异色小浮蝶」for the 异色 / 闪光 / 异色闪光 variants
(petSpecial 1-3), pet.petColorName「星彩小浮蝶」for 星彩; JP「異彩のハルウ」/「星彩のハルウ」. The name shows on the
plate of a wild kibo, above the HP bar of a boss and on the notice of a catch, so a name that holds one of
SHINY_WORDS (words_jp.json carries the JP words) is a special kibo.

Odds from the client data (pet.petDailyRefreshProb / petOnceRefreshProb, pet_special_boss_prob, per million):
小浮蝶 / 浮蝶 / 幻蝶 3238 on the 04:00 spawn and 647 on a respawn; the 森彩灵蝶 boss 2832 and 566.

    record = ShinyRecord.for_config(config)
    record.add('caught', '异色小浮蝶', plane=100000, position=(-300, 24), screenshot=path)
    record.save()
"""
import difflib
import re
import time

import cv2
import numpy as np
from alasio.logger import logger

from module.base.words import has_any_word
from module.config.config_file import ConfigFile
from module.ocr.ocr import Ocr

# CN words of the special variants, has_any_word() matches their JP words too
SHINY_WORDS = ('异色', '闪光', '星彩', '珍迹')
# The name line under the icon of a wild kibo plate, from the icon centre (measured on 小浮蝶 plates at 5-25 m:
# 「Lv.27」left of the icon, the name centred below it, 8 px glyphs). Wide enough for「异色小浮蝶」
PLATE_NAME_OFFSET = (-64, 5, 30, 20)
# Rows kept in the record
SHINY_RECORD_LIMIT = 200


def is_shiny_name(text):
    """
    Args:
        text (str): A kibo name read off the screen

    Returns:
        bool: If the name is the one of a special variant
    """
    return bool(text) and has_any_word(text, *SHINY_WORDS)


def plate_name(image, plate):
    """
    The name on a wild kibo plate, read once when the plate is chosen as the target.

    Args:
        image: Screenshot, RGB
        plate (KiboPlate):

    Returns:
        str: '' if unreadable
    """
    x, y = plate.icon
    dx1, dy1, dx2, dy2 = PLATE_NAME_OFFSET
    area = (max(x + dx1, 0), max(y + dy1, 0), min(x + dx2, 1280), min(y + dy2, 720))
    if area[2] - area[0] < 20 or area[3] - area[1] < 8:
        return ''
    return Ocr(area, name='OCR_PLATE_NAME').ocr_single_line(image).strip()


class ShinyRecord:
    """
    config/<config>.kibo_shiny.json: every special kibo the farm met or an egg held, newest last.
    Rows: {'time', 'status' ('seen' | 'caught' | 'left' | 'hatched'), 'name', 'plane', 'position', 'screenshot'}
    """

    def __init__(self, file, readonly=False):
        self.file = file
        self.readonly = readonly
        data = file.load() if (not readonly and file.exists()) else {}
        self.rows = list(data.get('rows') or [])

    @classmethod
    def for_config(cls, config):
        return cls(ConfigFile(config, 'kibo_shiny'), readonly=bool(getattr(config, 'is_template_config', False)))

    def add(self, status, name, plane=0, position=None, screenshot='', now=None):
        row = {
            'time': int(time.time() if now is None else now),
            'status': status,
            'name': name,
            'plane': int(plane or 0),
            'position': [round(position[0], 1), round(position[1], 1)] if position else None,
            'screenshot': screenshot,
        }
        self.rows.append(row)
        self.rows = self.rows[-SHINY_RECORD_LIMIT:]
        logger.warning(f'[KiboShiny] {status}: {name} at {plane} {row["position"]}')
        return row

    def count(self, status, since=0):
        return sum(1 for r in self.rows if r.get('status') == status and r.get('time', 0) >= since)

    def save(self):
        if not self.readonly:
            self.file.save({'rows': self.rows})


# Screen px of one glyph of a plate name (小浮蝶 spans 24 px on a plate of 12-20); a special name is two glyphs
# longer (异色 / 星彩, JP 異彩の / 星彩の)
PLATE_GLYPH_PX = 8
# Luma of the white name glyphs
PLATE_NAME_WHITE = 200


def _clean(text):
    return re.sub(r'[^぀-ヿ一-鿿]', '', text or '')


def plate_name_width(image, plate):
    """
    Width in px of the white glyphs of the name line of a plate, 0 if none.
    """
    x, y = plate.icon
    dx1, dy1, dx2, dy2 = PLATE_NAME_OFFSET
    x1, y1, x2, y2 = max(x + dx1, 0), max(y + dy1, 0), min(x + dx2, 1280), min(y + dy2, 720)
    if x2 - x1 < 8 or y2 - y1 < 4:
        return 0
    luma = cv2.cvtColor(np.ascontiguousarray(image[y1:y2, x1:x2]), cv2.COLOR_RGB2GRAY)
    cols = np.where((luma >= PLATE_NAME_WHITE).sum(axis=0) >= 2)[0]
    if not len(cols):
        return 0
    return int(cols[-1] - cols[0] + 1)


def name_is_plain(text, width, names):
    """
    Whether a plate surely names a plain (not special) kibo of `names`: the read text is as long as one of the
    names and close to it, and the glyphs on the screen are as wide as that name. A special name is two glyphs
    longer on both counts; anything else (a part read, a wide glow behind the plate) is not sure.

    Args:
        text (str): Name read off the plate
        width (int): plate_name_width()
        names (iterable[str]): Plain names it may be (CN and JP)

    Returns:
        bool:
    """
    if is_shiny_name(text):
        return False
    clean = _clean(text)
    if not clean or width <= 0:
        return False
    for name in names:
        name = _clean(name)
        if not name or len(clean) != len(name):
            continue
        if difflib.SequenceMatcher(None, clean, name).ratio() < 0.6:
            continue
        # Glyphs measured as wide as the name: not wider (a special name), not much narrower (glyphs not found)
        if len(name) * PLATE_GLYPH_PX * 0.6 <= width <= (len(name) + 1) * PLATE_GLYPH_PX:
            return True
    return False
