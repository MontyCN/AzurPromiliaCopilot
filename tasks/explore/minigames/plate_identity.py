"""What the name on a wild plate says. It never proves that a kibo is ordinary.

异色 and 星彩 carry a word in the name. A 闪光 kibo has no name of its own for 192 of the 196 species that can be one
and most likely shows the plain one, the name of a 珍迹 kibo is unknown (game data, 12-22). So `ordinary` below is the
name of a species, not a permission to strike.
- special: a word of 异色 / 闪光 / 星彩 / 珍迹 (JP 異彩 / 星彩). One read is enough, the visit ends.
- attacker: a species of the challenge's own enemy group, one wrong glyph allowed when no other species is as near.
- ordinary: the exact name of another species, read twice alike on two frames.
- unknown: everything else, also a species read once. A special name that lost part of its prefix is no species.
An unknown plate that sits where an attacker was read a moment ago keeps that identity, nothing else is inherited.
"""
import math
from dataclasses import dataclass
from functools import lru_cache

from alasio.logger import logger

from module.base.lang import game_lang
from module.base.words import variants
from module.ocr.ocr import Ocr
from tasks.kibo.plate import KiboPlate
from tasks.kibo.shiny import PLATE_NAME_OFFSET, SHINY_WORDS, _clean, is_shiny_name

SPECIAL, ATTACKER, ORDINARY, UNKNOWN = 'special', 'attacker', 'ordinary', 'unknown'
# A plate this near to where one was, this short after, is the same one
SAME_PX = 60.
SAME_SECONDS = 1.2
# The cyan ring of an ordinary plate; a kibo a few metres away shows it twice as large (camps._close_ring)
RING_PX = 17.
# The name line alone, from the icon. The wide PLATE_NAME_OFFSET takes the wheat beside it along: 20354 read 小岩蹄 on
# 2 of 9 frames with it, on 4 with this one. A name too long for it is read with the wide one.
NAME_OFFSETS = ((-54, 5, 22, 22), PLATE_NAME_OFFSET)
# Frames kept of names nobody could read, per visit and seconds apart
KEEP_FRAMES = 3
KEEP_GAP = 2.


@dataclass
class ClosePlate(KiboPlate):
    """A plate too near for the icon template, found by its ring."""
    scale: float = 2.


def edits(a, b):
    """Levenshtein distance of two short names."""
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return row[-1]


@lru_cache(maxsize=2)
def species_names(lang):
    """Every species name of the client's language, the way a read is cleaned."""
    from tasks.kibo.keywords import KiboSpecies

    names = {_clean(getattr(s, lang, '')) for s in KiboSpecies.instances.values()}
    return frozenset(n for n in names if len(n) >= 2 and not is_shiny_name(n))


def enemy_names(enemies, lang=None):
    """Names of the species of some enemy ids, in the client's language."""
    from tasks.kibo.keywords import KiboSpecies

    lang = lang or game_lang()
    return tuple(sorted({getattr(s, lang) for s in KiboSpecies.instances.values()
                         if set(s.enemies) & set(enemies) and getattr(s, lang, '')}))


def _nearly_special(clean):
    """
    A special word with one glyph read wrong, 异色 as 昇色, at the start of the name. 星棱塔 and five more
    species begin like that too, so an exact species name is looked for first.
    """
    words = {_clean(w) for word in SHINY_WORDS for w in variants(word)}
    return any(len(clean) > len(w) >= 2 and edits(clean[:len(w)], w) <= 1 for w in words)


def name_kind(text, attackers, lang=None):
    """
    What one read says.

    Args:
        text: Name line as read
        attackers: Names of the challenge's own enemies
        lang: 'cn' or 'jp', None for the client's

    Returns:
        str: SPECIAL, ATTACKER, ORDINARY (a species, to be read twice) or UNKNOWN
    """
    if is_shiny_name(text):
        return SPECIAL
    clean = _clean(text)
    if len(clean) < 2:
        return UNKNOWN
    species = species_names(lang or game_lang())
    attackers = {_clean(n) for n in attackers}
    if clean in attackers:
        return ATTACKER
    if clean in species:
        return ORDINARY
    if _nearly_special(clean):
        return UNKNOWN
    near = {n for n in species | attackers if len(n) == len(clean) and edits(n, clean) == 1}
    return ATTACKER if near and near <= attackers else UNKNOWN


@dataclass
class _Track:
    icon: tuple
    time: float
    text: str
    kind: str
    # When the name itself last said attacker
    attacker_at: float = -math.inf


class PlateReader:
    """The plates of one visit, frame after frame."""

    def __init__(self, ui, spec, attackers):
        self.ui = ui
        self.spec = spec
        self.attackers = attackers
        self.tracks = []
        self.image = None
        self.result = []
        self.kept = 0
        self.kept_at = -math.inf

    def look(self, plates, now):
        """
        Read every plate of the current screenshot.

        Args:
            plates: list[KiboPlate]
            now: Monotonic seconds

        Returns:
            list[tuple[KiboPlate, str]]: Each plate with its kind
        """
        image = self.ui.device.image
        if image is self.image:
            return self.result
        self.image = image
        before = [t for t in self.tracks if now - t.time <= SAME_SECONDS]
        self.tracks, self.result = [], []
        for plate in plates:
            text, kind = self._read(image, plate)
            old = min(before, key=lambda t: math.dist(t.icon, plate.icon), default=None)
            if old is not None and math.dist(old.icon, plate.icon) > SAME_PX:
                old = None
            track = _Track(plate.icon, now, _clean(text), kind, old.attacker_at if old else -math.inf)
            seen = kind
            if kind == ATTACKER:
                track.attacker_at = now
            elif kind == ORDINARY and (old is None or old.kind != ORDINARY or old.text != track.text):
                kind = UNKNOWN
            elif kind == UNKNOWN and now - track.attacker_at <= SAME_SECONDS:
                kind = ATTACKER
            logger.info(f'Plate pl={self.spec.id}: {plate} {text!r} reads {seen}, taken as {kind}')
            self.tracks.append(track)
            self.result.append((plate, kind))
            if seen == UNKNOWN:
                self._keep(now)
        return self.result

    def _read(self, image, plate):
        x, y = plate.icon
        scale = getattr(plate, 'scale', 1.)
        text, kind = '', UNKNOWN
        for offset in NAME_OFFSETS:
            x1, y1, x2, y2 = (round(v * scale) for v in offset)
            area = max(x + x1, 0), max(y + y1, 0), min(x + x2, 1280), min(y + y2, 720)
            if area[2] - area[0] < 20 or area[3] - area[1] < 8:
                break
            read = Ocr(area, name='OCR_PLATE_NAME').ocr_single_line(image).strip()
            kind = name_kind(read, self.attackers)
            text = read if kind != UNKNOWN or len(read) > len(text) else text
            if kind != UNKNOWN:
                break
        return text, kind

    def _keep(self, now):
        if self.kept < KEEP_FRAMES and now - self.kept_at >= KEEP_GAP:
            self.kept += 1
            self.kept_at = now
            self.ui._mg_diag(self.spec, 'plate')
