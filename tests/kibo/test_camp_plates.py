"""
Plates of particle camps, and the star of lock-on. collection/kibo/camp_plates.webp: cut out of the pictures production
kept on 12-24. Of its eleven plates the reading before took two, this one nine.
"""
import math
from pathlib import Path

import numpy as np
import pytest
from alasio.base.image.imfile import image_load

from tasks.explore.minigames.challenge_plates import PlateGate
from tasks.kibo import shiny
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.plate import KiboPlate, guard_plates, plate_over
from tasks.kibo.shiny import plate_reading
from tasks.map.control.lockon import lock_star

COLLECTION = Path(__file__).parents[2] / 'collection' / 'kibo'
GURULU, BLACK_WHITE, CHICKEN = 500213, 500557, 500298
# (x1, y1, x2, y2) of the cut-outs with a star, the star, and the plate over it
STARS = [
    ((120, 60, 350, 275), (292, 245), (317, 125), GURULU),
    ((400, 60, 505, 265), (462, 235), (475, 92), BLACK_WHITE),
    ((560, 190, 670, 400), (620, 378), (629, 212), CHICKEN),
]
LOCKON = (784, 484, 878, 552)


@pytest.fixture(scope='module')
def image():
    return image_load(str(COLLECTION / 'camp_plates.webp'))


@pytest.fixture(scope='module')
def plates(image):
    return guard_plates(image, area=(0, 20, 1280, 680))


def only(image, *areas):
    part = image * 0
    for x1, y1, x2, y2 in areas:
        part[y1:y2, x1:x2] = image[y1:y2, x1:x2]
    return part


@pytest.mark.parametrize('at, species', [
    ((317, 125), GURULU), ((174, 80), GURULU), ((475, 92), BLACK_WHITE), ((629, 212), CHICKEN),
    # Right before the camera
    ((819, 75), GURULU),
    # Read as 菇哈咖 and 菇咖路 character by character
    ((216, 465), GURULU), ((655, 465), GURULU), ((215, 605), GURULU), ((655, 605), GURULU),
    # As 菇哈嘻 and 碧咖焙: a species that is not known may be as far off
    ((435, 465), 0), ((435, 605), 0),
])
def test_plates_of_camps(image, plates, at, species):
    plate = min(plates, key=lambda p: math.dist(p.icon, at))
    assert math.dist(plate.icon, at) < 12
    names = PlateGate(None, species=[], label='test').known
    assert plate_reading(image, plate, names)[::2] == (species, '' if species else 'text')
    # A species that is not known is no other one, however much its name is like it
    others = {name: other for name, other in names.items() if other != species}
    assert not plate_reading(image, plate, others)[0]


@pytest.mark.parametrize('at', [(890, 260), (1110, 260), (230, 400)])
def test_a_special_kibo_is_told_by_its_name(at, monkeypatch):
    image = image_load(str(COLLECTION / 'plate_names.webp'))
    x, y = at
    plate = guard_plates(image, area=(x - 130, y - 40, x + 70, y + 50))[0]
    species, name, why = plate_reading(image, plate, PlateGate(None, species=[], label='test').known)
    assert not species and (name, why) == ('星彩松野鹿', 'special')
    # With words that are not known: the species is that of the camp, and still it is not taken
    monkeypatch.setattr(shiny, '_name_lines', lambda names: names)
    assert not plate_reading(image, plate, PlateGate(None, species=[], label='test').known)[0]


@pytest.mark.parametrize('area, star, at, species', STARS)
def test_the_plate_of_what_is_locked_on(image, plates, area, star, at, species):
    part = only(image, area, LOCKON)
    found = lock_star(part)
    assert found is not None and math.dist(found, star) <= 3
    over = [plate for plate in plates if plate_over(part, plate, found) < math.inf]
    assert len(over) == 1 and math.dist(over[0].icon, at) < 12
    # With the button off there is no lock, whatever looks like its star
    assert lock_star(only(image, area)) is None


def test_no_star(image):
    assert lock_star(only(image, LOCKON, (700, 40, 870, 140))) is None


@pytest.mark.parametrize('star, over', [
    ((627, 420), 0.), ((660, 420), 33.), ((690, 420), math.inf), ((627, 320), math.inf), ((627, 600), math.inf)])
def test_a_plate_over_a_star(star, over):
    assert plate_over(None, KiboPlate((640, 300), 1., 1., level=True), star) == over


def test_the_list_has_every_name():
    """Those of species that are not found in the wild too: without them one is read as the name most like it"""
    names = PlateGate(None, species=[], label='test').known
    assert all(kibo.cn in names and kibo.jp in names for kibo in KiboSpecies.instances.values())
    assert names['土灵仔'] == 500182


@pytest.mark.parametrize('text, species', [('グルル', GURULU), ('グルハ', GURULU), ('グハハ', 0)])
def test_on_jp_the_text_has_to_say_the_same(monkeypatch, text, species):
    monkeypatch.setattr(shiny, 'game_lang', lambda: 'jp')
    image = image_load(str(COLLECTION / 'jp_plate_names.webp'))
    plate = guard_plates(image, area=(540, 80, 740, 170))[0]
    monkeypatch.setattr(shiny.OCR_MODEL, 'rec_among', lambda image, lines: (
        text, -.5, np.array([-1. if line == 'グルル' else -25. for line in lines])))
    names = PlateGate(None, species=[], label='test').known
    assert plate_reading(image, plate, names)[::2] == (species, '' if species else 'text')


@pytest.mark.parametrize('fits, taken', [
    # 松野鹿 against the most like it, and the text read
    ({'松野鹿': -1.}, True), ({'松野鹿': -12.}, False),
    # A similar name, or the same one with a word of a special kibo before it, fits nearly as well
    ({'松野鹿': -3., '木兜兜': -9.}, False), ({'松野鹿': -3., '星彩松野鹿': -9.}, False),
    ({'松野鹿': -3., '木兜兜': -12.}, True),
    # Nothing fits
    ({}, False),
])
def test_how_well_a_name_has_to_fit(monkeypatch, fits, taken):
    image = image_load(str(COLLECTION / 'plate_names.webp'))
    plate = guard_plates(image, area=(320, 220, 520, 310))[0]
    monkeypatch.setattr(shiny.OCR_MODEL, 'rec_among', lambda image, lines: (
        '松野鹿', -.5, np.array([fits.get(line, -25.) for line in lines])))
    species, *_ = plate_reading(image, plate, PlateGate(None, species=[], label='test').known)
    assert bool(species) == taken
