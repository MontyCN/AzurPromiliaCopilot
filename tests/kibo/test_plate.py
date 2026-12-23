from pathlib import Path

import cv2
import numpy as np
import pytest
from alasio.testing.screenshot import image

from tasks.combat.enemy import EnemyBar
from tasks.combat.field import FieldCombat
from tasks.kibo.catch import KiboCatchUI
from tasks.kibo.plate import KiboPlate, guard_plates, has_bar, kibo_level_plates, kibo_plates
from tasks.kibo.shiny import plate_name


def load(file):
    path = Path(__file__).parents[2] / 'collection' / 'combat' / f'{file}.webp'
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def near(plate, x, y, tolerance=4):
    return abs(plate.icon[0] - x) <= tolerance and abs(plate.icon[1] - y) <= tolerance


class TestPlate:
    @image('kibo/plate_starlink_night.webp')
    def test_starlink_night(self, main: KiboCatchUI):
        # Star-link mode at night, a 嘟噜 Lv.9 just right of the plain ring, its body below the plate
        plates = kibo_plates(main.device.image)
        assert len(plates) == 1 and near(plates[0], 693, 339)
        x, y = plates[0].body
        assert 670 <= x <= 685 and 370 <= y <= 395

    @image('kibo/plate_world_night.webp')
    def test_world_night(self, main: KiboCatchUI):
        # World HUD: the plate shows there too, the same size
        plates = kibo_plates(main.device.image)
        assert len(plates) == 1 and near(plates[0], 517, 340)

    @image('kibo/plate_starlink_day.webp')
    def test_starlink_day(self, main: KiboCatchUI):
        # Day, the kibo walks into the ring, its plate above the ring
        plates = kibo_plates(main.device.image)
        assert len(plates) == 1 and near(plates[0], 662, 290)

    @image('kibo/plate_none.webp')
    def test_none(self, main: KiboCatchUI):
        # No kibo near, the dot of the crosshair is no plate
        assert kibo_plates(main.device.image) == []

    @image('kibo/plate_world_day.webp')
    def test_world_day(self, main: KiboCatchUI):
        # Daylight, the plate of a 嘟噜 over bright wheat (the fourth template)
        plates = kibo_plates(main.device.image)
        assert any(near(p, 422, 326) for p in plates)

    @image('kibo/plate_world_pink.webp')
    def test_world_pink(self, main: KiboCatchUI):
        # A 浮蝶 at a 雾叶密林 camp over a glowing pink canopy: the ring darker than the scene (the fifth template,
        # live 12-20, missed by the four others)
        plates = kibo_plates(main.device.image)
        assert any(near(p, 622, 198) for p in plates)

    @image('kibo/plate_world_bright.webp')
    def test_world_bright(self, main: KiboCatchUI):
        # A 小浮蝶 against pale sky and rock
        plates = kibo_plates(main.device.image)
        assert any(near(p, 847, 82) for p in plates)


def test_a_plate_needs_its_level_box_left_of_the_icon():
    """PL10222 17:02: a firefly over the night sky matched the icon at 0.71 with nothing left of it."""
    import numpy as np

    from tasks.kibo.plate import KiboPlate, has_label

    sky = np.full((720, 1280, 3), 24, np.uint8)
    plate = KiboPlate(icon=(892, 193), similarity=.71)
    assert not has_label(sky, plate)
    # 「Lv.14」: light strokes in a dark box
    sky[189:198, 852:880:3] = 230
    assert has_label(sky, plate)


class TestPlateFast:
    """kibo_plates_fast() finds what kibo_plates() finds, at a fraction of the time (walk frames)"""

    @image('kibo/plate_starlink_night.webp')
    def test_starlink_night(self, main: KiboCatchUI):
        self.same(main.device.image)

    @image('kibo/plate_world_night.webp')
    def test_world_night(self, main: KiboCatchUI):
        self.same(main.device.image)

    @image('kibo/plate_world_day.webp')
    def test_world_day(self, main: KiboCatchUI):
        self.same(main.device.image)

    @image('kibo/plate_none.webp')
    def test_none(self, main: KiboCatchUI):
        from tasks.kibo.plate import kibo_plates_fast
        assert kibo_plates_fast(main.device.image) == []

    @staticmethod
    def same(frame):
        from tasks.kibo.plate import kibo_plates_fast
        fast = kibo_plates_fast(frame)
        for plate in kibo_plates(frame):
            assert any(near(p, *plate.icon, tolerance=2) for p in fast)


def level(x, y, scale=1.12):
    return KiboPlate(icon=(x, y), similarity=.8, scale=scale, level=True)


class TestNeverCaught:
    """弗利斯城邦 12-23: 木兜兜 and 林蓬蓬, neither ever caught, have no icon on their plates"""

    @image('kibo/plate_never_caught.webp')
    def test_seen_by_the_level(self, main: KiboCatchUI):
        assert kibo_plates(main.device.image) == []
        plates = sorted(guard_plates(main.device.image), key=lambda p: p.icon[0])
        assert len(plates) == 2 and near(plates[0], 374, 328, 8) and near(plates[1], 976, 260, 8)
        assert all(plate.level for plate in plates)
        assert plate_name(main.device.image, plates[0]) == '木兜兜'

    @image('kibo/plate_never_caught.webp')
    def test_no_fight_next_to_them(self, main: FieldCombat):
        assert len(main.field_kibo_plates()) == 2

    @image('kibo/plate_world_night.webp')
    def test_counted_once(self, main: KiboCatchUI):
        # With its icon and its level
        assert len(guard_plates(main.device.image)) == 1

    @image('kibo/plate_none.webp')
    def test_none(self, main: KiboCatchUI):
        assert guard_plates(main.device.image) == []

    # Enemies in a fight have a level too, over an HP bar: red, green, blue, nearly empty, tilted
    @pytest.mark.parametrize('file', [
        'field_elite', 'hud_moyin', 'hud_avatar', 'hp_blue', 'hp_blue_text_end', 'windup_far', 'lunge', 'manual_wave',
        'abyss_v_ready'])
    def test_enemies(self, file):
        screen = load(file)
        assert kibo_level_plates(screen, (150, 60, 1100, 600))
        assert not [p for p in guard_plates(screen, (150, 60, 1100, 600)) if p.level]


class TestBar:
    def test_line(self):
        # The bar on whatever ground, nearly empty as well; a name in its place is none
        screen = np.full((720, 1280, 3), 90, np.uint8)
        plate = level(600, 300)
        assert not has_bar(screen, plate)
        screen[316:320, 545:660] = 200
        screen[316:320, 545:552] = (220, 40, 40)
        assert has_bar(screen, plate)

    def test_covered_by_a_hit(self):
        # Half of the bar under an effect: a piece of red under the level tells
        screen = np.full((720, 1280, 3), 90, np.uint8)
        plate = level(600, 300)
        assert has_bar(screen, plate, [EnemyBar(550, 316, 40, 4)])
        # The bar of another enemy, not under it
        assert not has_bar(screen, plate, [EnemyBar(550, 360, 40, 4)])
        assert not has_bar(screen, plate, [EnemyBar(640, 316, 60, 4)])


@pytest.mark.parametrize('name', ['field_elite', 'windup_fire_fur', 'windup_fire_fur2', 'windup_fire_burst'])
def test_no_plate_on_the_bar_of_an_elite(name):
    """「Lv.40」 beside the bar at the top of the screen"""
    assert not [plate for plate in kibo_level_plates(load(name)) if plate.icon[1] < 75]
