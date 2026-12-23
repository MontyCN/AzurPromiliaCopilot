from pathlib import Path

import numpy as np
import pytest
from alasio.base.image.imfile import image_load

from tasks.map.control.lockon import is_lockon_active

COLLECTION = Path(__file__).parents[2] / 'collection'

ON = (
    'combat/hud_moyin', 'combat/hp_blue', 'combat/abyss_hud_icon', 'combat/abyss_v_ready', 'combat/field_elite',
    'combat/field_combo', 'combat/skill_moyin_one', 'combat/hud_xiaoyu', 'kibo/special_plate_fight',
    'map/control/lockon_grass_on',
)
# Off, with gold behind the see-through button: the star of a tracked quest, sand, dry grass, a wooden floor
OFF = (
    'map/control/lockon_quest_star', 'stroll/scan_idle', 'stroll/scan_glow_standing', 'stroll/scan_glow_run',
    'base/world_day', 'combat/team_s1_start', 'explore/herd/grass_heading', 'kibo/plate_world_day',
    'map/minimap/cone_flip_12054_after', 'trial/won_auto_exit', 'trial/jp_won_auto_exit', 'kibo/plate_none',
)


def frame(name):
    return image_load(str(COLLECTION / f'{name}.webp'))


@pytest.mark.parametrize('name', ON)
def test_on(name):
    assert is_lockon_active(frame(name))


@pytest.mark.parametrize('name', OFF)
def test_gold_behind_the_button_is_no_lock(name):
    assert not is_lockon_active(frame(name))


def test_no_picture():
    assert not is_lockon_active(None)
    assert not is_lockon_active(np.zeros((100, 100, 3), np.uint8))
