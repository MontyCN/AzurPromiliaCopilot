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
from dataclasses import replace
from functools import lru_cache

import cv2
import numpy as np
from alasio.base.image.imfile import crop
from alasio.logger import logger

from module.base.lang import game_lang
from module.base.words import has_any_word, variants
from module.config.config_file import ConfigFile
from module.ocr.models import OCR_MODEL
from module.ocr.ocr import Ocr
from tasks.kibo.keywords.ordinary import ORDINARY_GROUPS
from tasks.kibo.plate import plate_icon, plate_scale

# CN words of the special variants, has_any_word() matches their JP words too
SHINY_WORDS = ('异色', '闪光', '星彩', '珍迹')
# The name line under the icon of a wild kibo plate, from the icon centre (measured on 小浮蝶 plates at 5-25 m:
# 「Lv.27」left of the icon, the name centred below it, 8 px glyphs). Wide enough for「异色小浮蝶」
PLATE_NAME_OFFSET = (-64, 5, 30, 20)
# For plate_species(), px on a plate of normal size from its icon. The plate with room for a tag before the name, and
# the rows of the name in it
NAME_AREA = (-66, -14, 28, 20)
NAME_ROWS = (5, 18)
# Where the icon is: radius, and the share of white from which on something is there (.10-.27 with an icon). The ring
# around it
NAME_CARD = 7
NAME_CARD_WHITE = .06
NAME_RING = 10
# Middle of the name: that of 「Lv.N」, or that of 「Lv.N」 and the icon. How far it may be off: a hidden tag moves it
# by one glyph. 75 plates of 12-23: up to 1.6
NAME_MIDDLE = {False: -18.8, True: -13.7}
NAME_OFF = 2.2
# To the left it may be farther off, a hidden tag moves it to the right: up to 3.0 on 40 plates of camps, 12-24
NAME_OFF_LEFT = 3.6
# What looks like the icon and is not proven one: a light on a leaf before a plate without it, with a hidden tag, has
# the name 2.4 to the right of where it is on a plate with the icon
NAME_ICON = .55
NAME_OFF_ICON = 0.
# JP, 130 plates of 12-23: with the icon .1 to 2.6 farther left. None without it was seen, so none of those is sure. A
# tag has three glyphs, hidden it moves the name by 9
NAME_MIDDLE_JP = {True: -14.9}
# Width of a glyph, and how much a line may be off the name read. The same plates: 19.3-24.3 for three glyphs, 35.3-41.3
# for five
NAME_GLYPH = 7.5
NAME_GLYPH_JP = 6.5
NAME_WIDE = 3.
# The name is white, whatever shines through: difference of the channels
NAME_COLOUR = 70
# How much the plate is enlarged, and the widest gap between two glyphs then
NAME_ZOOM = 3
NAME_GAP = 14
# Logarithm of the likelihood of the name that fits best, and how much more likely it has to be than any other one.
# Plates of 12-23 and 12-24: 菇噜噜 read as 碧咖咖 -13.9 and 10.5, a part of a name behind grass 7.7
NAME_FIT = -20.
NAME_SURE = 8.
# How much less likely than the text read character by character it may be. A species that is not known is read well: on
# 271 plates of 12-19 to 12-24 with their own species left out, the name most like it was 10 and more behind the text.
# Of the right names 17 are farther off
NAME_OFF_TEXT = 9.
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


def _name_line(image, plate):
    """
    The name line of a plate enlarged, its glyphs are 8 px high on a far one and read badly as they are.

    Returns:
        tuple[tuple, float, float, bool]: Where the glyphs of the line are on the screen, their width, how far their
            middle is off the middle of a plate, both on a plate of normal size, and if the icon is proven or surely
            not there
        str: Why there is none: no glyphs, or the icon or the colour of the name is not that of an ordinary kibo
    """
    x, y = plate.icon
    left, top, right, bottom = (int(round(d * plate.scale)) for d in NAME_AREA)
    if x + left < 0 or y + top < 0 or x + right > image.shape[1] or y + bottom > image.shape[0]:
        return 'edge'
    size = [(NAME_AREA[i + 2] - NAME_AREA[i]) * NAME_ZOOM for i in (0, 1)]
    area = cv2.resize(np.ascontiguousarray(image[y + top:y + bottom, x + left:x + right]), size,
                      interpolation=cv2.INTER_CUBIC)
    luma = cv2.cvtColor(area, cv2.COLOR_RGB2GRAY)
    rows, columns = np.ogrid[:size[1], :size[0]]
    from_icon = np.hypot(columns / NAME_ZOOM + NAME_AREA[0], rows / NAME_ZOOM + NAME_AREA[1])
    icon = sure = plate_icon(image, plate)
    if not icon and (luma[from_icon < NAME_CARD] > 170).mean() >= NAME_CARD_WHITE:
        # No proof, and not nothing either: the icon in bad light, or a light on a leaf in front of the plate
        icon = plate_icon(image, plate, similarity=NAME_ICON)
        if not icon:
            return 'icon'
    else:
        sure = True
    middle = (NAME_MIDDLE_JP if game_lang() == 'jp' else NAME_MIDDLE).get(icon)
    if middle is None:
        return 'icon'
    # White strokes on whatever is behind them, without the ring of the icon
    glyphs = (cv2.morphologyEx(luma, cv2.MORPH_TOPHAT, np.ones((15, 15), np.uint8)) > 45) & (luma > 150)
    glyphs[from_icon < NAME_RING] = False
    line = slice(*((row - NAME_AREA[1]) * NAME_ZOOM for row in NAME_ROWS))
    columns = np.where(glyphs[line].sum(axis=0) >= 2)[0]
    if not len(columns):
        return 'no name'
    centre = (middle - NAME_AREA[0]) * NAME_ZOOM
    runs = np.split(columns, np.where(np.diff(columns) > NAME_GAP)[0] + 1)
    first, last = min(runs, key=lambda r: max(r[0] - centre, centre - r[-1], 0))[[0, -1]]
    strokes = area[line, first:last + 1][glyphs[line, first:last + 1]].astype(int)
    if np.median(strokes.max(axis=1) - strokes.min(axis=1)) > NAME_COLOUR:
        return 'colour'
    box = [int(round(value / NAME_ZOOM * plate.scale)) for value in (first - 6, line.start, last + 7, line.stop)]
    box = (x + left + max(box[0], 0), y + top + box[1], x + left + box[2], y + top + box[3])
    return box, (last - first + 1) / NAME_ZOOM, ((first + last) / 2 - centre) / NAME_ZOOM, sure


class OcrPlateSpecies(Ocr):
    def __init__(self, area, scale):
        super().__init__(area, name='OCR_PLATE_SPECIES')
        self.zoom = NAME_ZOOM / scale

    def pre_process(self, image):
        return cv2.resize(image, None, fx=self.zoom, fy=self.zoom, interpolation=cv2.INTER_CUBIC)

    def ocr_among(self, image, names):
        """
        Args:
            image (np.ndarray): Screenshot
            names (dict[str, int]): {name: species id} of every species

        Returns:
            tuple[str, str, float, float, float]: The text read character by character, the name that fits best, how
                well (NAME_FIT), how much less than the text (NAME_OFF_TEXT), and how much better than the best other
                species and the best name with a word of a special kibo before it (NAME_SURE)
        """
        start = time.time()
        lines = _name_lines(tuple(names))
        text, own, fits = OCR_MODEL.rec_among(self.pre_process(crop(image, self.area, copy=False)), lines)
        order = np.argsort(-fits)
        best = lines[order[0]]
        others = (fits[i] for i in order[1:] if names.get(lines[i]) != names.get(best))
        fit, sure = float(fits[order[0]]), float(fits[order[0]] - next(others))
        self._log(f'{text}, {best} {fit:.1f}, {own - fit:.1f} behind the text, {sure:.1f} before the next', start)
        return text, best, fit, own - fit, sure


@lru_cache(maxsize=4)
def _name_lines(names):
    """
    Returns:
        tuple[str, ...]: The names, and each with every word of a special kibo before it
    """
    words = [text for word in SHINY_WORDS for text in variants(word)]
    return names + tuple(word + name for word in (*words, *(f'{word}の' for word in words)) for name in names)


def plate_reading(image, plate, names):
    """
    The species of a plate that surely names an ordinary kibo. A name stands in the middle of its plate, so 「异色」 or
    「星彩」 before it makes the line two glyphs wider, and one glyph off the middle if something hides them: the line
    has to be as wide as the name and in the middle, and no other name, nor one with such a word, may fit the picture
    nearly as well.

    Args:
        image: Screenshot, RGB
        plate (KiboPlate):
        names (dict[str, int]): {name: species id} of every species

    Returns:
        tuple[int, str, str]: KiboSpecies id, 0 if it is not sure, the text read, and why it is not sure: 'size',
            'edge', 'icon', 'no name', 'colour', 'text', 'special' or 'place', '' if it is
    """
    from tasks.explore.minigames.camp_labels import name_of
    scale = plate_scale(image, plate)
    if not scale:
        return 0, '', 'size'
    plate = replace(plate, scale=scale)
    found = _name_line(image, plate)
    if isinstance(found, str):
        return 0, '', found
    box, width, off, sure = found
    text, name, fit, behind, before = OcrPlateSpecies(box, plate.scale).ocr_among(image, names)
    if fit < NAME_FIT or before < NAME_SURE:
        return 0, text, 'text'
    if name not in names:
        return 0, name, 'special'
    if behind > NAME_OFF_TEXT:
        return 0, text, 'text'
    jp = game_lang() == 'jp'
    if jp and (not sure or name_of(text, names, names) != names[name]):
        # On JP the text read has to say the same, there are too few plates of it to do without
        return 0, name, 'text'
    glyph = NAME_GLYPH_JP if jp else NAME_GLYPH
    left = NAME_OFF if jp else NAME_OFF_LEFT
    if (not -left <= off <= (NAME_OFF if sure else NAME_OFF_ICON)
            or abs(width - len(name) * glyph) > NAME_WIDE):
        logger.info(f'Plate {name}: {width:.0f} wide, {off:+.1f} off the middle, icon proven: {sure}, something may '
                    f'stand before the name')
        return 0, name, 'place'
    return names[name], name, ''


def plate_species(image, plate, names):
    """
    Returns:
        int: KiboSpecies id of plate_reading()
    """
    return plate_reading(image, plate, names)[0]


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
    'species' (KiboSpecies id) of a caught one if known, and 'unread' for a name that could not be read
    """

    def __init__(self, file, readonly=False):
        self.file = file
        self.readonly = readonly
        data = file.load() if (not readonly and file.exists()) else {}
        self.rows = list(data.get('rows') or [])

    @classmethod
    def for_config(cls, config):
        return cls(ConfigFile(config, 'kibo_shiny'), readonly=bool(getattr(config, 'is_template_config', False)))

    def add(self, status, name, plane=0, position=None, screenshot='', now=None, species=0, unread=False):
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
        if unread:
            row['unread'] = True
        self.rows.append(row)
        self.rows = self.rows[-SHINY_RECORD_LIMIT:]
        logger.warning(f'[KiboShiny] {status}: {name} at {plane} {row["position"]}')
        return row

    def name_seen(self, name, since, species=0):
        """
        The sightings since a time whose name could not be read get the one the catch told.

        Args:
            name (str): As in add()
            since (float): Unix time
            species (int): KiboSpecies id, 0 if unknown
        """
        for row in self.rows:
            if row.get('status') == 'seen' and row.get('time', 0) >= int(since) and row.get('unread'):
                row['name'] = name
                del row['unread']
                if species:
                    row['species'] = int(species)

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
