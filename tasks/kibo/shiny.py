"""
Special kibo (异色 / 闪光 / 星彩 / 珍迹): how one is told on the screen, and the record of each one the kibo farm
saw or caught and of each one hatched.

Variants of a species in the client data (numbers of pet.petDailyRefreshProb, texts of world_filter_mark 9901-9905):
1 异色, 2 闪光, 3 闪光异色, 4 星彩, 5 闪光星彩. Names: pet.nameSp「异色小浮蝶」for 异色, pet.petColorName「星彩小浮蝶」
for 星彩; JP「異彩のハルウ」/「星彩のハルウ」. A name with one of SHINY_WORDS (JP: words_jp.json) is a special kibo.

The other way round is NOT true: of the 196 species that can be 闪光 only the four of FLASH_NAMED have a name for it
(it says 异色), the other 192 most likely show their plain name, and no name of a 珍迹 kibo is in the data. No frame of
any special kibo has been seen yet (12-22).

So a plain name is no proof, and neither is a big map without a marker (the markers 9901-9905 look like those of the
呱呱 letters, not of every special kibo). What proves an ordinary enemy is its group: world_enemy_group.groupType 1 says
「不能刷出特殊奇波」. enemy_proof() is the one place that decides, the setting SpecialKibo.Unproven what the tasks do
with an enemy that is not proven.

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
from tasks.kibo.keywords.ordinary import ORDINARY_GROUPS

# CN words of the special variants, has_any_word() matches their JP words too
SHINY_WORDS = ('异色', '闪光', '星彩', '珍迹')
# The name line under the icon of a wild kibo plate, from the icon centre (measured on 小浮蝶 plates at 5-25 m:
# 「Lv.27」left of the icon, the name centred below it, 8 px glyphs). Wide enough for「异色小浮蝶」
PLATE_NAME_OFFSET = (-64, 5, 30, 20)
# KiboSpecies ids whose 闪光 variant has a name of its own (pet.nameSp, second entry): 小浮蝶 浮蝶 幻蝶 森彩灵蝶. Only
# for these a plain name means a plain kibo
FLASH_NAMED = frozenset({500043, 500044, 500045, 500185})
# What enemy_proof() says about an enemy
PROOF_ORDINARY = 'ordinary'
PROOF_SPECIAL = 'special'
PROOF_UNPROVEN = 'unproven'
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


def enemy_proof(groups=(), name='', species=(), special=False):
    """
    Whether an enemy can be a special kibo. Every task that attacks in the open world asks here.

    Args:
        groups (tuple[int, ...]): world_enemy_group ids of what stands here, () if not known
        name (str): Its name read off the screen, '' if not read
        species (tuple[int, ...]): KiboSpecies ids it can be, together with `name`
        special (bool): If a marker or a letter tells of a special kibo here

    Returns:
        str: PROOF_SPECIAL, never attacked; PROOF_ORDINARY; PROOF_UNPROVEN if nothing tells
    """
    if special or is_shiny_name(name):
        return PROOF_SPECIAL
    if groups and all(group in ORDINARY_GROUPS for group in groups):
        return PROOF_ORDINARY
    if name and species and all(i in FLASH_NAMED for i in species):
        return PROOF_ORDINARY
    return PROOF_UNPROVEN


def unproven_strict(config):
    """
    Returns:
        bool: If the player wants enemies that are not proven ordinary left alone (SpecialKibo.Unproven)
    """
    return getattr(getattr(config, 'SpecialKibo', None), 'Unproven', 'usual') == 'strict'


def plate_name(image, plate):
    """
    The name on a wild kibo plate, read once when the plate is chosen as the target.

    Args:
        image: Screenshot, RGB
        plate (KiboPlate):

    Returns:
        str: '' if unreadable
    """
    if plate.name is not None:
        return plate.name
    x, y = plate.icon
    dx1, dy1, dx2, dy2 = (int(round(d * plate.scale)) for d in PLATE_NAME_OFFSET)
    area = (max(x + dx1, 0), max(y + dy1, 0), min(x + dx2, 1280), min(y + dy2, 720))
    if area[2] - area[0] < 20 or area[3] - area[1] < 8:
        return ''
    plate.name = Ocr(area, name='OCR_PLATE_NAME').ocr_single_line(image).strip()
    return plate.name


def is_kibo_name(name):
    """
    Whether the text below a 「Lv.」 is a name at all: an enemy with an HP bar has none there, and neither has a word of
    the scene that looks like a level. Which kibo it is matters less, a single glyph is misread now and then.
    """
    return len(_clean(name)) >= 2


class ShinyRecord:
    """
    config/<config>.kibo_shiny.json: every special kibo the farm met or an egg held, newest last.
    Rows: {'time', 'status' ('seen' | 'caught' | 'left' | 'hatched'), 'name', 'plane', 'position', 'screenshot'},
    and 'species' (KiboSpecies id) of a caught one if known
    """

    def __init__(self, file, readonly=False):
        self.file = file
        self.readonly = readonly
        data = file.load() if (not readonly and file.exists()) else {}
        self.rows = list(data.get('rows') or [])

    @classmethod
    def for_config(cls, config):
        return cls(ConfigFile(config, 'kibo_shiny'), readonly=bool(getattr(config, 'is_template_config', False)))

    def add(self, status, name, plane=0, position=None, screenshot='', now=None, species=0):
        row = {
            'time': int(time.time() if now is None else now),
            'status': status,
            'name': name,
            'plane': int(plane or 0),
            'position': [round(position[0], 1), round(position[1], 1)] if position else None,
            'screenshot': screenshot,
        }
        if species:
            row['species'] = int(species)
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


def plate_width(width, plate):
    """
    Width on a plate as it would be on one of normal size, for PLATE_GLYPH_PX. The size of a plate found by its 「Lv.」
    is known in steps of 1.15: as wide as it may be, so that a big plate with a tag does not pass for a plain one.
    """
    return int(round(width / plate.scale * 1.07)) if plate.level else width


def plate_name_width(image, plate):
    """
    Width of the white glyphs of the name line of a plate, px of a plate of normal size, 0 if none.
    """
    x, y = plate.icon
    dx1, dy1, dx2, dy2 = (int(round(d * plate.scale)) for d in PLATE_NAME_OFFSET)
    x1, y1, x2, y2 = max(x + dx1, 0), max(y + dy1, 0), min(x + dx2, 1280), min(y + dy2, 720)
    if x2 - x1 < 8 or y2 - y1 < 4:
        return 0
    luma = cv2.cvtColor(np.ascontiguousarray(image[y1:y2, x1:x2]), cv2.COLOR_RGB2GRAY)
    cols = np.where((luma >= PLATE_NAME_WHITE).sum(axis=0) >= 2)[0]
    if not len(cols):
        return 0
    return plate_width(int(cols[-1] - cols[0] + 1), plate)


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
