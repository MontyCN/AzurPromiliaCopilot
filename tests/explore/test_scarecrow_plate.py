"""A scarecrow round starts and strikes only beside kibo whose names were read (coordinator, 12-22)."""
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from tasks.explore.minigames import plate_identity as identity, runner, scarecrow, scarecrow_plate
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.plate_identity import ATTACKER, ORDINARY, SPECIAL, UNKNOWN
from tasks.kibo.plate import KiboPlate
from tasks.map.world.world import FAILED, SKIP

BIRDS = {'cn': ('柔风鹰', '风剪鹰')}


@pytest.mark.parametrize('text, kind', [
    ('柔风鹰', ATTACKER), ('柔风膺', ATTACKER), ('小岩蹄', ORDINARY),
    ('异色小岩蹄', SPECIAL), ('星彩柔风鹰', SPECIAL),
    # A part of the prefix lost
    ('色小岩蹄', UNKNOWN), ('色柔风鹰', UNKNOWN),
    # 20354 and 20351 live: parts and garbled names
    ('小岩', UNKNOWN), ('小吉', UNKNOWN), ('小岩醉', UNKNOWN), ('桑风', UNKNOWN), ('乘风图', UNKNOWN),
    ('', UNKNOWN), ('14001', UNKNOWN), ('昇色柔风鹰', UNKNOWN),
    ('昇色小岩蹄', UNKNOWN), ('星形柔风鹰', UNKNOWN), ('星棱塔', ORDINARY), ('森彩灵蝶', ORDINARY),
])
def test_what_one_read_says(text, kind):
    assert identity.name_kind(text, BIRDS['cn'], 'cn') == kind


def test_what_one_read_says_in_japanese():
    from tasks.kibo.keywords import KiboSpecies

    birds = identity.enemy_names(scarecrow.ATTACKER_ENEMIES, 'jp')
    assert len(birds) == 2 and identity.enemy_names(scarecrow.ATTACKER_ENEMIES, 'cn') == BIRDS['cn']
    other = next(s.jp for s in KiboSpecies.instances.values() if s.cn == '小岩蹄')
    assert identity.name_kind(birds[0], birds, 'jp') == ATTACKER
    assert identity.name_kind(other, birds, 'jp') == ORDINARY
    assert identity.name_kind('異彩の' + other, birds, 'jp') == SPECIAL
    assert identity.name_kind('星彩の' + birds[0], birds, 'jp') == SPECIAL
    # A CN name is no name of the JP client
    assert identity.name_kind('小岩蹄', birds, 'jp') == UNKNOWN


def test_a_special_word_with_one_wrong_glyph_never_becomes_an_attacker():
    # A name of the same length as the attacker's, one glyph off it, but starting like 异色
    assert identity.name_kind('昇色鹰', ('异包鹰', '柔风鹰'), 'cn') == UNKNOWN
    assert identity.name_kind('異影のホ', ('異彰のホ',), 'jp') == UNKNOWN


def test_no_round_is_played_while_a_shiny_kibo_cannot_be_told(monkeypatch):
    ui = Mock()
    assert scarecrow.defend_scarecrow(ui, minigame_spec(20355)) == SKIP
    assert not ui.mock_calls


def _said(text):
    return text, identity.name_kind(text, BIRDS['cn'], 'cn')


def _reader(monkeypatch, texts):
    ui = Mock()
    reader = identity.PlateReader(ui, minigame_spec(20353), BIRDS['cn'])
    monkeypatch.setattr(identity, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(identity.PlateReader, '_read', lambda self, image, plate: _said(texts.pop(0)))

    def look(now, *icons):
        ui.device.image = object()
        return [kind for _, kind in reader.look([KiboPlate(icon, .8) for icon in icons], now)]

    return ui, reader, look


def test_an_ordinary_kibo_is_known_after_two_equal_reads_of_the_same_plate(monkeypatch):
    ui, reader, look = _reader(monkeypatch, ['小岩蹄', '小岩蹄', '小岩', '小岩蹄', '小岩蹄', '嘟噜'])
    assert look(0., (500, 300)) == [UNKNOWN]
    assert reader.look([], 0.) == reader.result  # The same frame is not a second read
    assert look(.3, (510, 300)) == [ORDINARY]
    assert look(.6, (515, 300)) == [UNKNOWN]  # Nothing is inherited for an ordinary kibo
    assert look(.9, (520, 300)) == [UNKNOWN]
    assert look(1.2, (900, 300)) == [UNKNOWN]  # Another plate
    assert look(1.5, (900, 300)) == [UNKNOWN]


def test_only_an_attacker_read_there_just_before_lends_its_name(monkeypatch):
    ui, reader, look = _reader(monkeypatch, ['柔风鹰', '桑风', '', '乘风图', '桑风', '异色柔风鹰'])
    assert look(0., (500, 300)) == [ATTACKER]
    assert look(.5, (520, 300), (800, 300)) == [ATTACKER, UNKNOWN]
    assert look(1., (530, 300)) == [ATTACKER]
    assert look(1.5, (530, 300)) == [UNKNOWN]  # 1.5 s after the name itself was read
    assert look(1.8, (530, 300)) == [SPECIAL]


def test_frames_of_unreadable_plates_are_kept_but_not_many(monkeypatch):
    ui, reader, look = _reader(monkeypatch, [''] * 40)
    for i in range(40):
        look(i * .5, (500, 300))
    assert ui._mg_diag.call_count == identity.KEEP_FRAMES


@pytest.mark.parametrize('card, level, plate', [(20, 12, True), (0, 3, False), (30, 0, False), (0, 30, False)])
def test_20354_a_pale_plate_has_a_card_and_a_level(monkeypatch, card, level, plate):
    """12-21 20:39:29: the visit ended silently, one bright pixel of the wheat was enough."""
    image = np.full((720, 1280, 3), (135, 131, 75), np.uint8)
    image[340:351, 569:580].reshape(-1, 3)[:] = 0
    core = image[340:351, 569:580].copy().reshape(-1, 3)
    core[:card] = 220
    image[340:351, 569:580] = core.reshape(11, 11, 3)
    image[345, 520:520 + level] = 220
    monkeypatch.setattr(scarecrow_plate, 'kibo_plates', lambda *a, **kw: [KiboPlate((574, 345), .53)])
    assert bool(scarecrow_plate.wheat_plates(image)) is plate


def _post(monkeypatch, plates, frames=60, step=.3):
    """The post with 调查 in reach. `plates(t)` gives (icon, name) of what stands there."""
    spec = minigame_spec(20353)
    dummy = spec.object_world_pos(spec.objects_by_tag('dummy')[0])
    ui = Mock()
    ui.t = 0.
    ui.is_in_main.return_value = ui._mg_move_to.return_value = True
    ui.appear.return_value = ui.is_combo.return_value = ui.is_auto_fighting.return_value = False
    ui.is_field_combat.return_value = False
    ui.field_special_kibo.return_value = None
    ui.minimap.position = (dummy[0] + 1., dummy[1])
    monkeypatch.setattr(scarecrow, 'time', SimpleNamespace(monotonic=lambda: ui.t))
    monkeypatch.setattr(scarecrow, '_position', lambda _: ui.minimap.position)
    monkeypatch.setattr(scarecrow, '_active', lambda _: False)
    monkeypatch.setattr(scarecrow, 'enemy_bars', lambda _: [])
    monkeypatch.setattr(scarecrow, '_plates', lambda ui, spec: [KiboPlate(icon, .8) for icon, _ in plates(ui.t)])
    monkeypatch.setattr(identity, 'game_lang', lambda: 'cn')
    monkeypatch.setattr(identity.PlateReader, '_read', lambda self, image, plate: _said(
        dict(plates(ui.t))[plate.icon]))
    monkeypatch.setattr(runner, 'find_safe_interact_row', Mock(return_value=('调查', 'investigate')))
    monkeypatch.setattr('tasks.explore.minigames.prompt.open_prompt', lambda *a, **kw: False)

    def loop(skip_first=False, timeout=None):
        for i in range(frames):
            if i or not skip_first:
                ui.t += step
                ui.device.image = object()
            yield i

    ui.loop.side_effect = loop
    return ui, spec, dummy


def test_a_round_starts_beside_an_ordinary_kibo(monkeypatch):
    ui, spec, dummy = _post(monkeypatch, lambda t: [((522, 319), '小岩蹄')])
    assert scarecrow._start(ui, spec, dummy) == 'triggered'
    ui.device.click.assert_called_once_with('investigate')


@pytest.mark.parametrize('name', ['异色小岩蹄', '星彩小岩蹄'])
@pytest.mark.parametrize('since', [0., 1.])
def test_a_special_kibo_ends_the_visit_before_the_start(monkeypatch, name, since):
    ui, spec, dummy = _post(monkeypatch, lambda t: [((522, 319), name if t >= since else '小岩蹄')])
    monkeypatch.setattr(runner, 'find_safe_interact_row', lambda *a, **kw: ('调查', 'x') if ui.t >= 1. else None)
    assert scarecrow._start(ui, spec, dummy) == SKIP
    ui.device.click.assert_not_called()


def test_an_unreadable_plate_is_looked_at_from_other_angles_then_left_without_a_failure(monkeypatch):
    ui, spec, dummy = _post(monkeypatch, lambda t: [((522, 319), '小吉')])
    assert scarecrow._start(ui, spec, dummy) == SKIP
    assert ui.joystick.camera_turn.call_count == 2
    ui.device.click.assert_not_called()


def test_the_round_starts_once_the_unreadable_kibo_is_gone(monkeypatch):
    ui, spec, dummy = _post(monkeypatch, lambda t: [((522, 319), '小吉')] if t < 3. else [])
    monkeypatch.setattr(ui.device, 'click', Mock(side_effect=lambda b: setattr(ui, 'clicked', ui.t)))
    assert scarecrow._start(ui, spec, dummy) == 'triggered'
    assert ui.clicked >= 3. + scarecrow.PLATE_GONE - .3


def test_an_enemy_still_blocks_the_start(monkeypatch):
    ui, spec, dummy = _post(monkeypatch, lambda t: [((522, 319), '小岩蹄')])
    ui.is_field_combat.return_value = True
    assert scarecrow._start(ui, spec, dummy) == FAILED
    ui.device.click.assert_not_called()


def _bar(x, w=80):
    return SimpleNamespace(center=(x, 100), w=w)


def _at(x, kind):
    return KiboPlate((x, 200), .8), kind


@pytest.mark.parametrize('kinds, bars, turn', [
    ([], [], None),
    ([_at(600, ORDINARY)], [], None),
    # Nothing known to strike, or the unread plate stands where the strike would go
    ([_at(600, UNKNOWN)], [], 0.),
    ([_at(600, UNKNOWN)], [_bar(640)], 0.),
    # The attacker is clear of it
    ([_at(200, UNKNOWN)], [_bar(700)], None),
    # The near target is beside it, another attacker is not: turn there
    ([_at(600, UNKNOWN)], [_bar(640), _bar(1000, 40)], pytest.approx(28.)),
    ([_at(600, UNKNOWN), _at(280, ATTACKER)], [], None),
])
def test_no_strike_towards_an_unread_plate(kinds, bars, turn):
    assert scarecrow._hold_strike(None, kinds, bars) == turn
