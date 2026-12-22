import numpy as np
from alasio.testing.screenshot import image

from assets.base.popup.asset import GUIDE_SPOT
from tasks.base.popup import guide_spot
from tasks.base.ui import UI
from tasks.kiboduel.kiboduel import KiboDuel


def touches(main, monkeypatch):
    out = []
    monkeypatch.setattr(main.device, 'click', lambda b: out.append(('click', b)))
    monkeypatch.setattr(main.device, 'long_click', lambda b, **_: out.append(('hold', b)), raising=False)
    return out


class TestGuideSpot:
    @image('map/mount_roulette_guide.webp')
    def test_mount_roulette_is_held(self, main: UI, monkeypatch):
        # Another player's WorldTrial 12-22: 长按打开坐骑轮盘, the walk waited under it until GameStuckError
        out = touches(main, monkeypatch)
        assert not main.is_in_main()
        assert main.ui_additional()
        (how, button), = out
        assert how == 'hold'
        # the mount button
        assert abs((button.area[0] + button.area[2]) / 2 - 68) <= 8
        assert abs((button.area[1] + button.area[3]) / 2 - 566) <= 8

    @image('kiboduel/map_guide_deselect.webp')
    def test_duelist_is_tapped(self, main: KiboDuel, monkeypatch):
        # Another player's KiboDuel 12-22: the last step of the tutorial came up while the map was being left
        out = touches(main, monkeypatch)
        assert main.ui_additional()
        (how, button), = out
        assert how == 'click'
        assert 130 <= button.area[0] < button.area[2] <= 285
        assert 118 <= button.area[1] < button.area[3] <= 165

    @image('kiboduel/map_guide_deselect.webp')
    def test_unknown_guide_is_left_to_the_player(self, main: UI, monkeypatch):
        monkeypatch.setattr('tasks.base.popup.GUIDE_SPOT_WORDS', ('坐骑轮盘',))
        out = touches(main, monkeypatch)
        assert not main.handle_guide_spot()
        assert out == []

    @image('kiboduel/map_tier1.webp')
    def test_no_guide(self, main: KiboDuel):
        assert not main.appear(GUIDE_SPOT)


class TestGuideSpotSides:
    def test_the_button_is_on_the_side_of_the_star(self):
        area = (500, 300, 740, 380)
        for star, way in (((500, 340), (-1, 0)), ((740, 340), (1, 0)), ((620, 300), (0, -1)), ((620, 380), (0, 1))):
            frame = np.full((720, 1280, 3), 60, dtype=np.uint8)
            frame[area[1]:area[3], area[0]:area[2]] = 250
            x, y = star
            bubble, target = guide_spot(frame, (x - 11, y - 11, x + 12, y + 12))
            assert bubble == area
            assert (target[0] + 6, target[1] + 6) == (x + way[0] * 57, y + way[1] * 57)

    def test_no_bubble(self):
        assert guide_spot(np.full((720, 1280, 3), 60, dtype=np.uint8), (600, 300, 623, 323)) is None
