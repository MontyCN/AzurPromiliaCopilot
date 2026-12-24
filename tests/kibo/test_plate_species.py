"""
The species a plate surely names. collection/kibo/plate_names.webp: plates cut out of frames of 12-23, of a camp of
木兜兜 and of a 星彩松野鹿 with plain ones around it.
"""
from pathlib import Path

import cv2
import pytest

from tasks.explore.minigames.challenge_plates import PlateGate
from tasks.kibo.plate import KiboPlate, guard_plates
from tasks.kibo.shiny import plate_species

NAMES = PlateGate(None, species=[], label='test').known


@pytest.fixture(scope='module')
def image():
    path = Path(__file__).parents[2] / 'collection' / 'kibo' / 'plate_names.webp'
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def plate(image, x, y):
    plates = guard_plates(image, area=(x - 130, y - 40, x + 70, y + 50))
    return plates[0] if plates else KiboPlate((x, y), 1., level=True)


@pytest.mark.parametrize('at, species', [
    # Without the icon of a species that was caught, 500518 with the blue box of an elite
    ((230, 120), 500516), ((450, 120), 500516), ((670, 120), 500518), ((890, 120), 500518),
    # Half behind a flower
    ((230, 260), 0),
    # With the icon
    ((450, 260), 500208), ((670, 260), 500208),
    # 星彩松野鹿
    ((890, 260), 0), ((1110, 260), 0), ((230, 400), 0),
])
def test_plates(image, at, species):
    assert plate_species(image, plate(image, *at), NAMES) == species


@pytest.mark.parametrize('dot', [0, 1.5, 2, 3, 4, 6])
@pytest.mark.parametrize('at', [(230, 120), (450, 120), (670, 120), (890, 120), (450, 260), (670, 260)])
def test_a_tag_that_does_not_show(image, at, dot):
    """
    The name shifted by the half of a tag of two glyphs, as if a leaf hid the tag, and a light on that leaf where the
    icon would be: the middle of a plate with an icon is farther right
    """
    found = plate(image, *at)
    x, y = at
    shifted = image.copy()
    if dot:
        cv2.circle(shifted, found.icon, int(round(dot * found.scale)), (240, 240, 240), -1)
    line = slice(y + int(5 * found.scale), y + int(20 * found.scale))
    move = int(round(7.5 * found.scale))
    shifted[line, x - 100 + move:x + 60] = image[line, x - 100:x + 60 - move]
    assert plate_species(shifted, found, NAMES) == 0


@pytest.fixture
def jp(monkeypatch):
    """Plates cut out of frames of the JP client, of 12-23: narrower glyphs, and a tag of three"""
    monkeypatch.setattr('tasks.kibo.shiny.game_lang', lambda: 'jp')
    path = Path(__file__).parents[2] / 'collection' / 'kibo' / 'jp_plate_names.webp'
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


@pytest.mark.parametrize('at, species', [
    ((230, 120), 500516), ((450, 120), 500517), ((670, 120), 500213), ((890, 120), 500298), ((1110, 120), 500369),
    # The last glyph 「ー」 is right below the icon
    ((450, 260), 500518),
    # Half behind grass, and 星彩のキャバード
    ((670, 260), 0), ((890, 260), 0), ((1110, 260), 0),
])
def test_jp_plates(jp, at, species):
    assert plate_species(jp, plate(jp, *at), NAMES) == species


@pytest.mark.parametrize('at', [(230, 120), (450, 120), (670, 120), (890, 120), (1110, 120), (450, 260)])
def test_a_jp_tag_that_does_not_show(jp, at):
    """「異彩の」 or 「星彩の」 hidden: the name moves by one glyph and a half"""
    found = plate(jp, *at)
    x, y = found.icon
    shifted = jp.copy()
    line = slice(y + int(9 * found.scale), y + int(20 * found.scale))
    move = int(round(9 * found.scale))
    shifted[line, x - 100 + move:x + 60] = jp[line, x - 100:x + 60 - move]
    assert plate_species(shifted, found, NAMES) == 0


def test_no_jp_plate_without_the_icon(image, monkeypatch):
    """None was seen yet, so where the name stands there is not known"""
    found = plate(image, 230, 120)
    assert plate_species(image, found, NAMES)
    monkeypatch.setattr('tasks.kibo.shiny.game_lang', lambda: 'jp')
    assert not plate_species(image, found, NAMES)


def test_a_name_of_another_colour(image):
    """As the level and the name on the big map: gold"""
    found = plate(image, 230, 120)
    gold = image.copy()
    gold[125:145, 150:250, 2] = gold[125:145, 150:250, 2] // 2
    assert plate_species(gold, found, NAMES) == 0


def test_the_word_special_on_screen(image, monkeypatch):
    gate = PlateGate(None, species=[500516], label='test')
    found = plate(image, 230, 120)
    # The row of the 木兜兜 alone, and with the 星彩松野鹿 on the same screen
    camp = image.copy()
    camp[200:] = 0
    assert gate.is_own(camp, found) and not gate.is_own(image, found)
    monkeypatch.setattr('tasks.explore.minigames.challenge_plates.special_plates', lambda image: ['SPECIAL'])
    assert not gate.is_own(camp.copy(), found)


def test_jp_names():
    gate = PlateGate(None, species=[500516, 500024], label='test')
    assert gate.names == {'ウッダ': 500516, '木兜兜': 500516, 'キャバード': 500024, '菜鸡': 500024}
    assert gate.every['菜鸡'] == 500024 and gate.every['フォーリー'] == 500518
