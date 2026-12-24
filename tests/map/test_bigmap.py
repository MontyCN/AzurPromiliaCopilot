import os

import pytest
from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from tasks.base.page import page_bigmap, page_bigmap_detail, page_bigmap_mark, page_worldmap
from tasks.map.bigmap.bigmap import (
    OCR_LABELS, BigMap, classify_teleport_icon, is_teleport_title, nearest_teleport)
from tasks.map.keywords import MapPlane, Teleport
from tasks.map.bigmap.view import BigmapView, NodeIcon, default_scale, find_player, locate_labels, locate_texture
from tests.sim import SimDevice

VALLEY = MapPlane.find(100000)
FRIS = MapPlane.find(101000)
VILLAGE = MapPlane.find(200000)


def distance(a, b):
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


@pytest.mark.parametrize('frames,expected', [
    (['detail', 'stale', 'loading', 'main'], True),
    (['detail', 'stale', 'refused'], False),
    (['detail', 'main'], True),
])
def test_last_teleport_tap_waits_for_the_transition_without_repeating(monkeypatch, frames, expected):
    from unittest.mock import Mock

    from tasks.map.bigmap import bigmap

    ui = BigMap.__new__(BigMap)
    timer = Mock()
    timer.started.return_value = True
    timer.reached.side_effect = lambda: ui.frame == 'refused'
    monkeypatch.setattr(bigmap, 'Timer', lambda *args, **kw: timer)

    def loop():
        for frame in frames:
            ui.frame = frame
            yield None

    ui.loop = loop
    ui.is_in_main = lambda: ui.frame == 'main'
    ui.appear = lambda a: ui.frame in ('detail', 'stale', 'refused')
    taps = []

    def tap(asset, interval):
        if ui.appear(asset):
            taps.append(ui.frame)
            return True
        return False

    ui.appear_then_click = tap
    ui.ui_additional = lambda: False
    assert ui._teleport_confirm(max_clicks=1) is expected
    assert ui.frame == frames[-1]
    assert taps == ['detail']
    timer.reset.assert_called_once_with()


class TestPage:
    @image('map/bigmap/open.webp')
    def test_bigmap(self, main: BigMap):
        assert not main.is_in_main()
        assert main.ui_get_current_page() == page_bigmap

    @image('map/bigmap/detail.webp')
    def test_detail(self, main: BigMap):
        # The detail panel covers the 世界地图 button
        assert not main.ui_page_appear(page_bigmap)
        assert main.ui_get_current_page() == page_bigmap_detail

    @image('map/bigmap/detail_locked.webp')
    def test_detail_in_fog(self, main: BigMap):
        assert main.ui_get_current_page() == page_bigmap_detail

    @image('map/bigmap/worldmap.webp')
    def test_worldmap(self, main: BigMap):
        assert main.ui_get_current_page() == page_worldmap

    @image('map/bigmap/mark.webp')
    def test_mark(self, main: BigMap):
        # 标记点 after a tap on the empty map: not a marker detail, closed by a tap on the map
        assert not main.ui_page_appear(page_bigmap_detail)
        assert main.ui_get_current_page() == page_bigmap_mark
        assert main.bigmap_title() == ''

    @image('map/bigmap/village.webp')
    def test_village(self, main: BigMap):
        assert main.ui_get_current_page() == page_bigmap

    @image('base/world_day.webp')
    def test_not_on_world(self, main: BigMap):
        assert not main.ui_page_appear(page_bigmap)
        assert not main.ui_page_appear(page_bigmap_detail)
        assert not main.ui_page_appear(page_worldmap)


class TestPlane:
    @image('map/bigmap/open.webp')
    def test_valley(self, main: BigMap):
        assert main.bigmap_plane() == VALLEY

    @image('map/bigmap/fog_edge.webp')
    def test_valley_over_fog(self, main: BigMap):
        # The name is written over the black of the fog, OCR reads '。新芽山谷'
        assert main.bigmap_plane() == VALLEY

    @image('map/bigmap/village.webp')
    def test_village(self, main: BigMap):
        assert main.bigmap_plane() == VILLAGE

    @image('map/bigmap/label_under_name.webp')
    def test_label_under_name_capture(self, main: BigMap):
        # The area label 风障山坞 drawn right under the map name (12-03 11:52): the old box (560, 26, 720, 64) read
        # '新靖山谷', the name row alone reads the name
        assert main.bigmap_plane() == VALLEY

    def test_label_under_name(self):
        # Reads of the name with the area label 风障山坞 under it (kibo track, live): no map, not another map
        candidates = [p for p in MapPlane.instances.values() if not p.parent_id]
        for text in ('新风障山坞', '新幢谷坞'):
            assert MapPlane.find_ocr(text, candidates=candidates) is None

    @image('map/bigmap/open.webp')
    def test_unreadable_name(self, main: BigMap):
        # An unreadable name is read again after a drag, PLANE_READS times, and then counts as unknown
        from tasks.map.bigmap.bigmap import OCR_PLANE, PLANE_READS
        drags = []
        main._bigmap_drag_counted = lambda dx, dy: drags.append((dx, dy))
        main.device.screenshot = lambda: main.device.image
        reads = iter(['新风障山坞', '新幢谷坞', '新风障山坞'])
        original = OCR_PLANE.ocr_single_line
        OCR_PLANE.ocr_single_line = lambda image: next(reads)
        try:
            assert main.bigmap_plane_read() is None
        finally:
            OCR_PLANE.ocr_single_line = original
        assert len(drags) == PLANE_READS - 1
        # Readable at once: no drag
        drags.clear()
        assert main.bigmap_plane_read() == VALLEY and not drags

    @image('map/bigmap/worldmap.webp')
    def test_worldmap_entries(self, main: BigMap):
        entry = main._worldmap_entry(VALLEY)
        assert entry is not None
        x1, y1, x2, y2 = entry.button
        assert 540 < (x1 + x2) / 2 < 660 and 320 < (y1 + y2) / 2 < 360
        entry = main._worldmap_entry(VILLAGE)
        assert entry is not None
        x1, y1, x2, y2 = entry.button
        assert 480 < (x1 + x2) / 2 < 590 and 480 < (y1 + y2) / 2 < 520
        # 弗利斯城邦 opens at 星识等级 25, the world map of this account does not have it yet
        assert main._worldmap_entry(MapPlane.find(101000)) is None


class TestZoom:
    @image('map/bigmap/open.webp')
    def test_default(self, main: BigMap):
        assert not main.bigmap_zoom_changed()

    @image('map/bigmap/zoom_max.webp')
    def test_changed(self, main: BigMap):
        assert main.bigmap_zoom_changed()

    @image('map/bigmap/zoom_max.webp')
    def test_measured_scale(self, main: BigMap):
        # At the largest zoom the texture matches at the scale the knob gives, 3.60 px/m
        from tasks.map.bigmap.bigmap import ZOOM_KNOB_MAX, ZOOM_KNOB_MIN, ZOOM_SCALE_MAX, ZOOM_SCALE_MIN
        ratio = (main.bigmap_zoom_knob() - ZOOM_KNOB_MIN) / (ZOOM_KNOB_MAX - ZOOM_KNOB_MIN)
        scale = ZOOM_SCALE_MIN + (ZOOM_SCALE_MAX - ZOOM_SCALE_MIN) * ratio
        view = locate_texture(main.device.image, VALLEY, scale=scale)
        assert view is not None
        assert abs(view.px_per_m - 3.60) < 0.05

    @image('map/bigmap/zoom_max.webp')
    def test_max(self, main: BigMap):
        from assets.map.bigmap.asset import BIGMAP_ZOOM_KNOB
        from module.base.button import get_button
        assert main.match_template(BIGMAP_ZOOM_KNOB, similarity=0.7)
        x1, _, x2, _ = get_button(BIGMAP_ZOOM_KNOB).area
        assert 775 <= (x1 + x2) / 2 <= 783

    @image('map/bigmap/fris_zoom15.webp')
    def test_zoom_measure_storm_15(self, main: BigMap):
        # 弗利斯城邦 at 15% zoom: real scale is ~0.995 px/m (~7% below guess 1.073) with swirling storm overlay
        main.plane = FRIS
        main._bigmap_zoom_knob_settled = lambda: main.bigmap_zoom_knob()
        main.loop = lambda timeout=None: iter([None])
        assert main.bigmap_zoom_set(15)
        assert abs(main.view.px_per_m - 0.995) < 0.015
        # 贡多洛镇·简易节点 sits on the un-occluded west side at ~(88, 370)
        assert distance(main.view.screen(*Teleport.find(1010001).position), (88, 370)) < 6


class TestLocate:
    @image('map/bigmap/open.webp')
    def test_texture(self, main: BigMap):
        view = locate_texture(main.device.image, VALLEY)
        assert view is not None and view.method == 'texture'
        assert abs(view.px_per_m - 2.1215) < 0.001
        # The map opens centred on the player, standing at 猎影丘陵
        x, z = view.centre
        assert abs(x - (-94.0)) < 1.5 and abs(z - (-512.5)) < 1.5
        # Area labels on screen, OCR boxes: 灰石遗迹 (109,70,216,106), 风林遗迹 (1010,222,1123,265)
        label = view.screen(-318.969, -385.088)
        assert distance(label, (162.5, 88)) < 4
        label = view.screen(106.8, -458.7)
        assert distance(label, (1066.5, 243.5)) < 4

    @image('map/bigmap/open.webp')
    def test_labels(self, main: BigMap):
        results = OCR_LABELS.detect_and_ocr(main.device.image)
        view = locate_labels(results, VALLEY)
        assert view is not None and view.method == 'label'
        assert view.residual < 4
        texture = locate_texture(main.device.image, VALLEY)
        assert distance(view.origin, texture.origin) < 3
        # The scale fitted too, from the 5 labels
        free = locate_labels(results, VALLEY, scale=0)
        assert abs(free.px_per_m - 2.1215) < 0.02
        assert distance(free.screen(*free.centre), texture.screen(*free.centre)) < 3

    def test_name_is_no_label(self):
        # The big map of 弗利斯城邦 never explored (live 12-03): all fog, OCR finds only the map name at the top, and
        # 弗利斯城邦 is also an area label of that map; the name is no label, nothing to fit
        from dataclasses import dataclass

        @dataclass
        class Result:
            ocr_text: str
            center: tuple

        fris = MapPlane.find(101000)
        assert locate_labels([Result('弗利斯城邦', (640, 45)), Result('探索度lv0', (1222, 518))], fris) is None

    @image('map/bigmap/zoom_max.webp')
    def test_labels_other_zoom(self, main: BigMap):
        # Largest zoom: the texture at the opening zoom does not match, two labels give the scale
        assert locate_texture(main.device.image, VALLEY) is None
        view = locate_labels(OCR_LABELS.detect_and_ocr(main.device.image), VALLEY, scale=0)
        assert view is not None
        assert abs(view.px_per_m - 3.60) < 0.05

    @image('map/bigmap/fog_edge.webp')
    def test_fog_edge(self, main: BigMap):
        view = locate_texture(main.device.image, VALLEY)
        assert view is not None
        # The grey icon of 雾叶密林·星脉节点 (not activated) in the fog at (483, 258)
        node = view.screen(*Teleport.find(1000003).position)
        assert distance(node, (483, 258)) < 4

    @image('map/bigmap/detail_locked.webp')
    def test_fog(self, main: BigMap):
        # All black, nothing to match
        assert locate_texture(main.device.image, VALLEY, panel=True) is None

    @image('map/bigmap/detail.webp')
    def test_detail(self, main: BigMap):
        view = main.bigmap_locate(labels=False)
        assert view is not None
        # The selected marker is centred
        node = view.screen(*Teleport.find(1000001).position)
        assert distance(node, (640, 360)) < 3

    @image('map/bigmap/detail_cross.webp')
    def test_edge(self, main: BigMap):
        view = main.bigmap_locate(labels=False)
        # At the south edge of the map the selected marker cannot be centred
        node = view.screen(*Teleport.find(1000100).position)
        assert distance(node, (640, 555)) < 4

    @image('map/bigmap/village.webp')
    def test_village(self, main: BigMap):
        # 夏露露村 is turned by 180 degrees: north is down
        view = locate_texture(main.device.image, VILLAGE)
        assert view is not None
        assert abs(view.scale - default_scale(VILLAGE)) < 1e-6
        node = view.screen(*Teleport.find(2000001).position)
        assert distance(node, (717, 358)) < 4

    @image('map/bigmap/detail_cross.webp')
    def test_clamped(self, main: BigMap):
        # The map stops where its texture ends at the edge of the screen: at the south edge here
        view = main.bigmap_locate(labels=False)
        assert distance(view.clamped().origin, view.origin) < 2
        far = view.moved(0, -500).clamped()
        assert distance(far.origin, view.origin) < 2
        assert view.at_edge()

    @image('map/bigmap/open.webp')
    def test_not_at_edge(self, main: BigMap):
        assert not main.bigmap_locate(labels=False).at_edge()

    def test_view(self):
        view = BigmapView(VALLEY, default_scale(VALLEY), (839.5, -727.4))
        for point in ((0, 0), (-227.322, -602.819), (443.4, -106.9)):
            assert distance(view.world(*view.screen(*point)), point) < 1e-6
        moved = view.moved(-200, 0)
        assert distance(moved.screen(0, 0), (view.screen(0, 0)[0] - 200, view.screen(0, 0)[1])) < 1e-6


class TestTeleportTitleReworded:
    def test_client_words_a_node_differently(self):
        # the JP phone shows 森の番人の家 where the 1.0.2 data has 森番の家: the same node
        node = Teleport.find(1010006)
        assert is_teleport_title('森の番人の家・簡易ノード', node)
        assert not is_teleport_title('森の番人の家・簡易ノード', Teleport.find(1000001))

    def test_a_rewording_never_picks_another_node(self):
        for node in Teleport.instances.values():
            for other in Teleport.instances.values():
                if other.plane_id == node.plane_id and other.keywords() != node.keywords():
                    for name in other.keywords():
                        assert not is_teleport_title(name, node), (other.cn, node.cn)


class TestTeleport:
    @image('map/bigmap/detail.webp')
    def test_title(self, main: BigMap):
        title = main.bigmap_title()
        assert title == '狼嚎平原·星脉节点'
        assert is_teleport_title(title, Teleport.find(1000001))
        assert not is_teleport_title(title, Teleport.find(1000002))
        assert main.teleport_unlocked() is True

    @image('map/bigmap/detail_locked.webp')
    def test_locked(self, main: BigMap):
        assert is_teleport_title(main.bigmap_title(), Teleport.find(1000003))
        # 追踪 instead of 传送
        assert main.teleport_unlocked() is False

    @image('map/bigmap/detail_cross.webp')
    def test_title_is_whole(self, main: BigMap):
        # The node of 新芽山谷 that goes to the village, not the node in the village
        title = main.bigmap_title()
        assert title == '夏露露村'
        assert is_teleport_title(title, Teleport.find(1000100))
        assert not is_teleport_title(title, Teleport.find(2000001))
        assert is_teleport_title('夏露露村·星脉节点', Teleport.find(2000001))

    @image('map/bigmap/open.webp')
    def test_no_detail(self, main: BigMap):
        assert main.bigmap_title() == ''
        assert main.teleport_unlocked() is None

    def test_nearest(self):
        # From 猎影丘陵: 残迹深涧·简易节点 lands 95 m away, 狼嚎平原·星脉节点 162 m
        position = (-92.7, -511.3)
        assert nearest_teleport(VALLEY, position) == Teleport.find(1000012)
        assert nearest_teleport(VALLEY, position, exclude=[Teleport.find(1000012)]) == Teleport.find(1000001)
        # Two teleports land on the 星脉节点 of the village, the one on the map shown is preferred
        assert nearest_teleport(VILLAGE, (0, 0), current=VALLEY) == Teleport.find(1000100)
        assert nearest_teleport(VILLAGE, (0, 0), current=VILLAGE) == Teleport.find(2000001)
        # Gates are not teleports
        assert all(nearest_teleport(VALLEY, t.position).kind != 'gate' for t in VALLEY.teleports)


class TestArrival:
    @image('map/bigmap/arrival.webp')
    def test_player_at_landing(self, main: BigMap):
        # Opened right after teleporting to 狼嚎平原·星脉节点: the map is centred on the player,
        # who stands on the landing point of the teleport
        main.bigmap_plane()
        view = main.bigmap_locate(labels=False)
        assert distance(view.centre, Teleport.find(1000001).landing) < 1.5

    @image('map/bigmap/arrival.webp')
    def test_view_at(self, main: BigMap):
        # The map opens centred on the player: the view predicted from the landing is the one the texture finds,
        # the start of a goto on a map all fog
        landing = Teleport.find(1000001).landing
        predicted = main.bigmap_view_at(VALLEY, landing)
        assert predicted.method == 'predict'
        found = locate_texture(main.device.image, VALLEY)
        assert distance(predicted.origin, found.origin) < 5
        # Near an edge the map stops there
        corner = main.bigmap_view_at(VALLEY, (-1050., 1050.))
        assert corner.origin[0] <= 0 and corner.origin[1] <= 0

    @image('map/bigmap/arrival.webp')
    def test_arrow(self, main: BigMap):
        # The orange arrow, half hidden behind the icon of the node
        assert distance(find_player(main.device.image), (640, 358)) < 3

    @image('map/bigmap/fog_edge.webp')
    def test_arrow_off_screen(self, main: BigMap):
        # The player is off screen, the arrow in a dark disc at the bottom only points to it
        assert find_player(main.device.image) is None

    @image('map/bigmap/open.webp')
    def test_arrow_with_glow(self, main: BigMap):
        # The arrow pulses, the glow around it is the same orange
        assert distance(find_player(main.device.image), (638, 360)) < 3

    @image('map/bigmap/arrival.webp')
    def test_prior(self, main: BigMap):
        # Near a prior the search is local, a prediction 60 px off is corrected
        view = locate_texture(main.device.image, VALLEY)
        found = locate_texture(main.device.image, VALLEY, prior=view.moved(60, -40))
        assert found is not None and distance(found.origin, view.origin) < 1

    @image('map/bigmap/fris_storm.webp')
    def test_storm_occluded(self, main: BigMap):
        # Central swirling storm covers the middle/right; block-voting locates from the clear western terrain
        view = locate_texture(main.device.image, FRIS)
        assert view is not None and distance(view.centre, (941.4, 364.9)) < 4
        shifted = locate_texture(main.device.image, FRIS, prior=view.moved(80, -60))
        assert shifted is not None and distance(shifted.origin, view.origin) < 2

    @image('map/bigmap/fris_storm_edge.webp')
    def test_storm_occluded_edge(self, main: BigMap):
        # ~80% of the screen is covered by the storm vortex at north-west 弗利斯城邦
        view = locate_texture(main.device.image, FRIS)
        assert view is not None and distance(view.centre, (940.2, 705.0)) < 5
        shifted = locate_texture(main.device.image, FRIS, prior=view.moved(-60, 50))
        assert shifted is not None and distance(shifted.origin, view.origin) < 3

    @image('map/bigmap/fris_zoom15.webp')
    def test_region_labels(self, main: BigMap):
        # At zoomed-out scales, MapLabel names are hidden and MapRegion banners (area_pos) appear instead
        from dataclasses import dataclass
        from tasks.map.keywords import MapRegion

        results = OCR_LABELS.detect_and_ocr(main.device.image)
        view = locate_labels(results, FRIS, scale=0.995 / FRIS.px_per_m)
        assert view is not None and view.method == 'label'
        assert distance(view.screen(*MapRegion.find(101004).area_pos), (1139, 447)) < 4
        assert distance(view.centre, (1205, 581)) < 8
        # When the right detail panel is open, labels inside PANEL_AREA are ignored
        assert locate_labels(results, FRIS, scale=0.995 / FRIS.px_per_m, panel=True) is None

        @dataclass
        class Result:
            ocr_text: str
            center: tuple

        # Tolerate 1-char OCR typo on region banners (live: 狼嚎平原 read as 狼豪平原 at min zoom)
        typo_fit = locate_labels([
            Result('雾叶密林', (399, 16)),
            Result('缘岩山地', (1024, 26)),
            Result('倚风林地', (795, 282)),
            Result('狼豪平原', (536, 360)),
        ], VALLEY, scale=0)
        assert typo_fit is not None and abs(typo_fit.px_per_m - 0.6514) < 0.01 and typo_fit.residual < 2


class TestDrag:
    @image('map/bigmap/open.webp')
    def test_drag(self, main: BigMap):
        # The content moves 2/3 of the finger's way: 300 px left is a 450 px drag
        moved = main._bigmap_drag(-300, 0)
        assert moved == (-300, 0)
        (p1, p2), = [drag[:2] for drag in main.device.drags]
        assert abs((p2[0] - p1[0]) - (-450)) < 1 and abs(p2[1] - p1[1]) < 1

    @image('map/bigmap/open.webp')
    def test_drag_clamped(self, main: BigMap):
        # One drag goes at most across DRAG_AREA (150, 145, 1135, 575): ~656.7 horizontal, ~286.7 vertical
        from tasks.map.bigmap.bigmap import DRAG_AREA
        dx, dy = main._bigmap_drag(-2000, 900)
        assert -680 < dx < -650 and 280 < dy < 290
        # Endpoints stay inside DRAG_AREA, clear of the top (y<=132) and bottom (y>=587) pinned-marker bands
        x1, y1, x2, y2 = DRAG_AREA
        (p1, p2), = [drag[:2] for drag in main.device.drags]
        assert x1 <= p1[0] <= x2 and y1 <= p1[1] <= y2
        assert x1 <= p2[0] <= x2 and y1 <= p2[1] <= y2

    @pytest.mark.parametrize('dx, dy, retry', [(600, 300, 0), (430, 190, 0), (600, 300, 1), (340, 290, 1)])
    @image('map/bigmap/open.webp')
    def test_drag_does_not_start_on_the_level_plate(self, main: BigMap, dx, dy, retry):
        # 弗利斯 12-24 11:29: from (150, 145) and (167, 145), on the plate of the world level, the map did not move
        from tasks.map.bigmap.bigmap import DRAG_RATIO, on_level_plate
        moved = main._bigmap_drag(dx, dy, retry=retry)
        (p1, p2), = [drag[:2] for drag in main.device.drags]
        assert not on_level_plate(p1)
        assert moved == pytest.approx(((p2[0] - p1[0]) * DRAG_RATIO, (p2[1] - p1[1]) * DRAG_RATIO))
        assert moved[0] > 0 and moved[1] > 0


class TestNodeIcon:
    @image('map/bigmap/open.webp')
    def test_icons(self, main: BigMap):
        view = locate_texture(main.device.image, VALLEY)
        for teleport in (Teleport.find(1000001), Teleport.find(1000012)):
            point = view.screen(*teleport.position)
            similarity, centre = NodeIcon.get(teleport.icon_file).find(main.device.image, point)
            assert similarity > 0.8
            assert distance(centre, point) < 6

    @image('map/bigmap/arrival.webp')
    def test_not_drawn(self, main: BigMap):
        # Right after the map opened, 残迹深涧·简易节点 (not activated, far from the player) is not drawn yet
        view = locate_texture(main.device.image, VALLEY)
        teleport = Teleport.find(1000012)
        similarity, _ = NodeIcon.get(teleport.icon_file).find(main.device.image, view.screen(*teleport.position))
        assert similarity < NodeIcon.SIMILARITY
        # The player's arrow over the icon of 狼嚎平原·星脉节点 still lets it match
        teleport = Teleport.find(1000001)
        similarity, _ = NodeIcon.get(teleport.icon_file).find(main.device.image, view.screen(*teleport.position))
        assert similarity >= NodeIcon.SIMILARITY

    @image('map/bigmap/fog_edge.webp')
    def test_in_fog(self, main: BigMap):
        view = locate_texture(main.device.image, VALLEY)
        teleport = Teleport.find(1000003)
        similarity, centre = NodeIcon.get(teleport.icon_file).find(main.device.image, view.screen(*teleport.position))
        assert similarity >= NodeIcon.SIMILARITY


class TestCoveredIcon:
    @image('map/bigmap/node_under_arrow.webp')
    def test_node_under_arrow(self, main: BigMap):
        # The player stands on 倚风林地·星脉节点: the arrow covers the icon, the match alone misses it
        from tasks.map.bigmap.bigmap import is_icon_covered
        view = locate_texture(main.device.image, VALLEY)
        teleport = Teleport.find(1000002)
        point = view.screen(*teleport.position)
        similarity, _ = NodeIcon.get(teleport.icon_file).find(main.device.image, point)
        assert similarity < NodeIcon.SIMILARITY
        assert is_icon_covered(main.device.image, view, point)

    @image('map/bigmap/arrival.webp')
    def test_not_covered(self, main: BigMap):
        # Where nothing is drawn, nothing covers anything: 残迹深涧·简易节点 before the map drew it
        from tasks.map.bigmap.bigmap import is_icon_covered
        view = locate_texture(main.device.image, VALLEY)
        assert not is_icon_covered(main.device.image, view, view.screen(*Teleport.find(1000012).position))

    def test_two_misses(self):
        from tasks.map.bigmap.bigmap import TELEPORT_MISSES
        assert TELEPORT_MISSES == 2

    @image('map/bigmap/node_under_arrow.webp')
    def test_predicted_view(self, main: BigMap):
        # The icon under the arrow counts as covered where the view is localised, on a view predicted under the fog
        # the texture under the point says nothing: no icon there is unknown, nothing is tapped
        teleport = Teleport.find(1000002)
        view = locate_texture(main.device.image, VALLEY)
        main.loop = lambda timeout=None: iter([None])
        main.view = view
        point = view.screen(*teleport.position)
        assert main._teleport_icon(teleport, point) == point
        main.view = view.moved(0, 0)
        assert main.view.method == 'predict'
        assert main._teleport_icon(teleport, point) is None


class TestHome:
    @image('map/bigmap/home.webp')
    def test_home(self, main: BigMap):
        # The big map inside the homestead (homeicons, 12-03 23:14): titled 家园, its own zoom, the 栗栗花 bags
        home = MapPlane.find(701001)
        assert main.ui_page_appear(page_bigmap)
        assert main.bigmap_plane() == home
        view = locate_texture(main.device.image, home)
        assert view is not None and abs(view.px_per_m - 3.95) < 0.05
        assert distance(view.screen(-69.33, -2.98), (697, 283)) < 6
        assert distance(view.screen(-37.0, -50.1), (515, 405)) < 8
        # The map opens centred on the player
        assert distance(find_player(main.device.image), (640, 360)) < 4


class Indoors(SimDevice):
    """Inside a building of 弗利斯城邦: the world HUD, a tap on the minimap does nothing"""

    def __init__(self, clock):
        self.frame = image_load(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                                             'collection', 'base', 'world_day.webp'))
        super().__init__(clock)

    def render(self):
        return self.frame


class TestIndoors:
    def test_bigmap_unavailable(self, clock):
        # story / nav 12-04: inside 弗利斯领主家 the big map button does nothing, bigmap_open() tapped it until
        # GameTooManyClickError. It gives up after BIGMAP_OPEN_TAPS taps, and the taps leave the click record
        from module.config.config import Config
        from tasks.map.bigmap.bigmap import BIGMAP_OPEN_TAPS, BigmapUnavailable
        device = Indoors(clock)
        main = BigMap(Config('template'), device=device)
        with pytest.raises(BigmapUnavailable):
            main.bigmap_open()
        taps = [c for c in device.clicks if getattr(c, 'name', '') == 'MAIN_GOTO_BIGMAP']
        assert len(taps) == BIGMAP_OPEN_TAPS
        assert 'MAIN_GOTO_BIGMAP' in device.records_removed
        # The callers take it as unknown: no position, no map set
        assert main.bigmap_player() is None
        assert main.bigmap_plane_set(101000) is None


class Outdoors(Indoors):
    """The world HUD; a tap on the minimap opens the big map"""

    def __init__(self, clock):
        root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
        self.bigmap = image_load(os.path.join(root, 'collection', 'map', 'bigmap', 'open.webp'))
        self.opened = False
        super().__init__(clock)

    def render(self):
        return self.bigmap if self.opened else self.frame

    def on_click(self, button):
        if button.name == 'MAIN_GOTO_BIGMAP':
            self.opened = True


class TestOutdoors:
    def test_bigmap_opens(self, clock):
        from module.config.config import Config
        device = Outdoors(clock)
        main = BigMap(Config('template'), device=device)
        main.bigmap_scale = 0.3
        main.bigmap_open()
        assert main.ui_current == page_bigmap
        assert [c.name for c in device.clicks] == ['MAIN_GOTO_BIGMAP']
        # Opened again: at the opening zoom
        assert main.bigmap_scale is None


class GotoMap(SimDevice):
    """Big map that drags with the finger, stops at `max_oy` if set, and zooms out around the screen centre"""

    def __init__(self, clock, centre=(0., -500.), scale=None, max_oy=None, zoom_ok=True):
        from tasks.map.bigmap.view import SCREEN_CENTRE
        root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
        self.frame = image_load(os.path.join(root, 'collection', 'map', 'bigmap', 'open.webp'))
        self.scale = default_scale(VALLEY) if scale is None else scale
        u, v = VALLEY.world_to_map(*centre)
        self.origin = (SCREEN_CENTRE[0] - self.scale * u, SCREEN_CENTRE[1] - self.scale * v)
        self.max_oy = self.origin[1] if max_oy is True else max_oy
        self.zoom_ok = zoom_ok
        self.zooms = []
        super().__init__(clock)

    def render(self):
        return self.frame

    def on_drag(self, p1, p2):
        from tasks.map.bigmap.bigmap import DRAG_RATIO
        dx = (p2[0] - p1[0]) * DRAG_RATIO
        dy = (p2[1] - p1[1]) * DRAG_RATIO
        ox = self.origin[0] + dx
        oy = min(self.origin[1] + dy, self.max_oy) if self.max_oy is not None else self.origin[1] + dy
        self.origin = BigmapView(VALLEY, self.scale, (ox, oy)).clamped().origin

    def bind(self, main: BigMap):
        from tasks.map.bigmap.bigmap import ZOOM_SCALE_DEFAULT, ZOOM_SCALE_MAX, ZOOM_SCALE_MIN
        from tasks.map.bigmap.view import SCREEN_CENTRE
        main.plane = VALLEY
        main.bigmap_locate = lambda prior=None, labels=True: BigmapView(
            VALLEY, self.scale, self.origin, method='texture')

        def zoom_set(percent):
            self.zooms.append(percent)
            if not self.zoom_ok:
                return False
            cx, cz = BigmapView(VALLEY, self.scale, self.origin, method='texture').centre
            self.scale = (ZOOM_SCALE_MIN + (ZOOM_SCALE_MAX - ZOOM_SCALE_MIN) * percent / 100) * (
                default_scale(VALLEY) / ZOOM_SCALE_DEFAULT)
            u, v = VALLEY.world_to_map(cx, cz)
            self.origin = BigmapView(
                VALLEY, self.scale, (SCREEN_CENTRE[0] - self.scale * u, SCREEN_CENTRE[1] - self.scale * v)
            ).clamped().origin
            if self.max_oy is not None:
                self.max_oy = self.origin[1]
            main.bigmap_scale = self.scale
            main.view = BigmapView(VALLEY, self.scale, self.origin, method='texture')
            return True

        main.bigmap_zoom_set = zoom_set
        return main


class TestLevelPlate:
    def test_a_point_under_the_plate_is_brought_out_from_under_it(self, clock):
        # 12-24 11:30: 弗利斯城·星脉节点 at (266, 155), the taps opened the page of the world level
        from module.config.config import Config
        from tasks.map.bigmap.bigmap import on_level_plate
        device = GotoMap(clock, centre=(0., -500.))
        main = device.bind(BigMap(Config('template'), device=device))
        view = main.bigmap_locate()
        target = view.world(266., 155.)
        assert view.screen(*target) == pytest.approx((266., 155.))
        point = main.bigmap_goto(target)
        assert point is not None and not on_level_plate(point)
        assert len(device.drags) == 1

    def test_a_map_that_does_not_scroll_is_zoomed_out(self, clock):
        from module.config.config import Config
        from tasks.map.bigmap.bigmap import GOTO_ZOOM_OUT, on_level_plate
        device = GotoMap(clock, centre=(0., -500.), max_oy=True)
        main = device.bind(BigMap(Config('template'), device=device))
        device.on_drag = lambda p1, p2: None
        point = main.bigmap_goto(main.bigmap_locate().world(266., 155.))
        assert device.zooms == [GOTO_ZOOM_OUT]
        assert point is not None and not on_level_plate(point)


class TestGotoZoomOut:
    def test_scroll_edge_zooms_out(self, clock):
        # The map stops scrolling north at (0, -500): (0, -280) is off screen at 50% zoom, inside MAP_TAP_AREA at 15%
        from module.config.config import Config
        from tasks.map.bigmap.bigmap import GOTO_ZOOM_OUT, MAP_TAP_AREA
        device = GotoMap(clock, centre=(0., -500.), max_oy=True)
        main = device.bind(BigMap(Config('template'), device=device))
        point = main.bigmap_goto((0., -280.))
        assert point is not None
        x1, y1, x2, y2 = MAP_TAP_AREA
        assert x1 <= point[0] <= x2 and y1 <= point[1] <= y2
        assert device.zooms == [GOTO_ZOOM_OUT]
        assert main.bigmap_scale == device.scale
        assert distance(main.view.screen(0., -280.), point) < 1e-6

    def test_drag_limit_zooms_out(self, clock):
        # With drags=2, (0, -100) from (0, -650) is still off screen after 2 drags; zooming out resets count and
        # finishes in one more drag
        from module.config.config import Config
        from tasks.map.bigmap.bigmap import GOTO_ZOOM_OUT, MAP_TAP_AREA
        device = GotoMap(clock, centre=(0., -650.))
        main = device.bind(BigMap(Config('template'), device=device))
        point = main.bigmap_goto((0., -100.), drags=2)
        assert point is not None
        x1, y1, x2, y2 = MAP_TAP_AREA
        assert x1 <= point[0] <= x2 and y1 <= point[1] <= y2
        assert device.zooms == [GOTO_ZOOM_OUT]

    def test_unreachable_does_not_zoom_twice(self, clock):
        # Even at 15% zoom (0, 400) stays off screen: bigmap_goto zooms out at most once and returns None
        from module.config.config import Config
        from tasks.map.bigmap.bigmap import GOTO_ZOOM_OUT
        device = GotoMap(clock, centre=(0., -500.), max_oy=True)
        main = device.bind(BigMap(Config('template'), device=device))
        assert main.bigmap_goto((0., 400.)) is None
        assert device.zooms == [GOTO_ZOOM_OUT]

        # Same when count >= drags is hit a second time after zooming out
        device = GotoMap(clock, centre=(0., -650.))
        main = device.bind(BigMap(Config('template'), device=device))
        assert main.bigmap_goto((0., 400.), drags=1) is None
        assert device.zooms == [GOTO_ZOOM_OUT]

    def test_zoom_out_fails_and_already_at_min(self, clock):
        from module.config.config import Config
        from tasks.map.bigmap.bigmap import GOTO_ZOOM_OUT, ZOOM_SCALE_MIN
        device = GotoMap(clock, centre=(0., -500.), max_oy=True, zoom_ok=False)
        main = device.bind(BigMap(Config('template'), device=device))
        assert main.bigmap_goto((0., -280.)) is None
        assert device.zooms == [GOTO_ZOOM_OUT]

        device = GotoMap(clock, centre=(0., -500.), scale=ZOOM_SCALE_MIN, max_oy=True)
        main = device.bind(BigMap(Config('template'), device=device))
        main.bigmap_scale = ZOOM_SCALE_MIN
        assert main.bigmap_goto((0., 400.)) is None
        assert device.zooms == []

    def test_nudge_drag_triggers_retry(self, clock):
        # A drag intercepted by a UI widget can nudge ~15 px (<15% of a >300 px drag); bigmap_goto must retry
        # from DRAG_RETRY_SHIFT instead of repeating the same stuck drag
        from module.config.config import Config
        from tasks.map.bigmap.bigmap import DRAG_RETRY_SHIFT, MAP_TAP_AREA

        device = GotoMap(clock, centre=(0., -500.))
        orig_on_drag = device.on_drag

        def flaky_drag(p1, p2):
            if abs(p1[0] - 642.5) < 50:
                # Primary drag near centre gets intercepted and barely nudges 15 px
                device.origin = (device.origin[0], device.origin[1] + 15)
            else:
                orig_on_drag(p1, p2)

        device.on_drag = flaky_drag
        main = device.bind(BigMap(Config('template'), device=device))
        point = main.bigmap_goto((0., -200.))
        assert point is not None
        x1, y1, x2, y2 = MAP_TAP_AREA
        assert x1 <= point[0] <= x2 and y1 <= point[1] <= y2
        assert device.zooms == []
        # Should have shifted away from primary centre via DRAG_RETRY_SHIFT rather than staying stuck
        assert any(abs((d[0][0] + d[1][0]) / 2 - 642.5 - DRAG_RETRY_SHIFT[0][0]) < 20 for d in device.drags)

    def test_storm_occlusion_preserves_prior(self, clock):
        # If local and whole-map locate both return None with fog_ratio < FOG_MIN (100% storm occlusion),
        # bigmap_goto searches the whole map once, then trusts prior instead of falling into BLIND_DRAGS
        from module.config.config import Config
        from tasks.map.bigmap.bigmap import BLIND_DRAGS, MAP_TAP_AREA

        device = GotoMap(clock, centre=(0., -500.))
        main = device.bind(BigMap(Config('template'), device=device))
        seen = []

        def locate_with_blackout(prior=None, labels=True):
            seen.append((prior is None, labels))
            view = BigmapView(VALLEY, device.scale, device.origin, method='texture')
            # Pretend target neighbourhood (z > -320) is completely hidden by storm clouds
            if view.centre[1] > -320:
                return None
            return view

        main.bigmap_locate = locate_with_blackout
        point = main.bigmap_goto((0., -280.))
        assert point is not None
        x1, y1, x2, y2 = MAP_TAP_AREA
        assert x1 <= point[0] <= x2 and y1 <= point[1] <= y2
        assert device.zooms == []
        # Whole-map recovery pass attempted with labels=True, without wandering into BLIND_DRAGS
        assert (True, True) in seen
        assert len(device.drags) < len(BLIND_DRAGS)


class TestClassifyTeleportIcon:
    @image('map/bigmap/open.webp')
    def test_open_mixed(self, main: BigMap):
        view = locate_texture(main.device.image, VALLEY)
        # 狼嚎平原·星脉节点 (unlocked) and 残迹深涧·简易节点 (locked) in the same view
        wolf = Teleport.find(1000001)
        deep = Teleport.find(1000012)
        assert classify_teleport_icon(main.device.image, view.screen(*wolf.position), wolf.kind) == 'activated'
        assert classify_teleport_icon(main.device.image, view.screen(*deep.position), deep.kind) == 'locked'

    @image('map/bigmap/label_under_name.webp')
    def test_label_under_name_mixed(self, main: BigMap):
        view = locate_texture(main.device.image, VALLEY)
        # 缘岩山地·星脉节点 (unlocked) and 风障山坞·简易节点 (locked) in the same view
        ridge = Teleport.find(1000004)
        wind = Teleport.find(1000014)
        assert classify_teleport_icon(main.device.image, view.screen(*ridge.position), ridge.kind) == 'activated'
        assert classify_teleport_icon(main.device.image, view.screen(*wind.position), wind.kind) == 'locked'

    @image('map/bigmap/fog_edge.webp')
    def test_locked_star_in_fog(self, main: BigMap):
        view = locate_texture(main.device.image, VALLEY)
        fog = Teleport.find(1000003)
        assert classify_teleport_icon(main.device.image, view.screen(*fog.position), fog.kind) == 'locked'

    @image('map/bigmap/node_under_arrow.webp')
    def test_occluded_and_simple_activated(self, main: BigMap):
        view = locate_texture(main.device.image, VALLEY)
        # 倚风林地·星脉节点 is covered by the player's orange arrow -> None (falls back to click)
        wind_star = Teleport.find(1000002)
        breeze = Teleport.find(1000013)
        assert classify_teleport_icon(main.device.image, view.screen(*wind_star.position), wind_star.kind) is None
        assert classify_teleport_icon(main.device.image, view.screen(*breeze.position), breeze.kind) == 'activated'

    @image('map/bigmap/elites.webp')
    def test_star_activated_and_simple_occluded(self, main: BigMap):
        view = locate_texture(main.device.image, VALLEY)
        wind_star = Teleport.find(1000002)
        breeze = Teleport.find(1000013)
        assert classify_teleport_icon(
            main.device.image, view.screen(*wind_star.position), wind_star.kind) == 'activated'
        assert classify_teleport_icon(main.device.image, view.screen(*breeze.position), breeze.kind) is None

    @image('map/bigmap/arrival.webp')
    def test_not_drawn_yet(self, main: BigMap):
        view = locate_texture(main.device.image, VALLEY)
        wolf = Teleport.find(1000001)
        deep = Teleport.find(1000012)
        assert classify_teleport_icon(main.device.image, view.screen(*wolf.position), wolf.kind) == 'activated'
        assert classify_teleport_icon(main.device.image, view.screen(*deep.position), deep.kind) is None

    @image('map/bigmap/village.webp')
    def test_village_and_edge_cases(self, main: BigMap):
        view = locate_texture(main.device.image, VILLAGE)
        village = Teleport.find(2000001)
        assert classify_teleport_icon(main.device.image, view.screen(*village.position), village.kind) == 'activated'
        assert classify_teleport_icon(main.device.image, (640, 360), 'gate') is None
        assert classify_teleport_icon(main.device.image, (-50, -50), 'star_node') is None

    @image('map/bigmap/fris_storm_edge.webp')
    def test_fris_simple_activated(self, main: BigMap):
        view = locate_texture(main.device.image, FRIS)
        gondolo = Teleport.find(1010001)
        assert classify_teleport_icon(main.device.image, view.screen(*gondolo.position), gondolo.kind) == 'activated'

    def test_simple_node_uses_visible_zoom_out_above_33_percent(self, clock):
        from module.config.config import Config
        from tasks.map.bigmap.bigmap import SIMPLE_NODE_ZOOM_OUT

        device = GotoMap(clock, centre=(0., -650.))
        main = device.bind(BigMap(Config('template'), device=device))
        # Custom zoom_out=SIMPLE_NODE_ZOOM_OUT keeps MarkerType 44 simple_node visible (>33%) on zoom-out fallback
        main.bigmap_goto((0., 400.), drags=1, zoom_out=SIMPLE_NODE_ZOOM_OUT)
        assert device.zooms == [SIMPLE_NODE_ZOOM_OUT]
        assert SIMPLE_NODE_ZOOM_OUT > 33
