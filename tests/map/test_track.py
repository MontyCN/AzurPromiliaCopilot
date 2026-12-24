"""
The marker of a tracked node on the world HUD (追踪 on the big map), the position it gives
"""
import math

import pytest
from alasio.testing.screenshot import image

from tasks.base.ui import UI
from tasks.map.bigmap.track import TrackedMarker, marker_position, tracked_marker
from tasks.map.resource.resource import view_angle


class TestTrackedMarker:
    @image('map/track/tracked.webp')
    def test_tracked(self, main: UI):
        # 雾叶密林·星脉节点 tracked from near 灰石遗迹 (12-03 15:10): its icon left of the character, "296m" below
        marker = tracked_marker(main)
        assert marker is not None
        assert abs(marker.point[0] - 225.5) < 4 and abs(marker.point[1] - 338) < 4
        assert marker.distance == 296
        # The view is to the east, the node north by west: held at the left edge, a green arrow beside it
        assert marker.held

    @image('map/track/tracked_far.webp')
    def test_tracked_far(self, main: UI):
        # 融冬湖·星脉节点 tracked, seen from the landing of 弗利斯城邦 under the fog (12-03 20:39): "712m" (705 m on
        # the map); the template of the icon cut from the capture above did not match it, the crystal by colour does
        marker = tracked_marker(main)
        assert marker is not None
        assert abs(marker.point[0] - 247.5) < 4 and abs(marker.point[1] - 433) < 4
        assert marker.distance == 712
        assert marker.held

    @image('map/track/tracked_simple.webp')
    def test_tracked_simple(self, main: UI):
        # 风障山坞·简易节点 tracked from 缘岩山地 (12-03 15:20): a smaller icon, "179m" below
        marker = tracked_marker(main, kind='simple_node')
        assert marker is not None
        assert abs(marker.point[0] - 938) < 4 and abs(marker.point[1] - 196) < 4
        assert marker.distance == 179
        assert marker.held

    @image('map/track/untracked.webp')
    def test_untracked(self, main: UI):
        # The same place after 取消追踪: no marker
        assert tracked_marker(main) is None

    @image('map/track/fog_landing.webp')
    def test_fog(self, main: UI):
        # The landing of 弗利斯城邦 under the fog of war, nothing tracked
        assert tracked_marker(main) is None


class TestMarkerPosition:
    def test_position(self):
        node = (100., 200.)
        # The node straight ahead, the camera to the north: the player 50 m south of it
        player = marker_position(TrackedMarker((640, 300), 50), node, 0.)
        assert math.dist(player, (100., 150.)) < 1e-6
        # 21.1 degrees right of the middle with the camera to the east, 21.2 for her with the node 1000 m away
        player = marker_position(TrackedMarker((880, 300), 1000), node, 90.)
        assert math.dist(player, (100. - 932.6, 200. + 360.9)) < 2.
        # Held at the edge of the view: its direction is unknown
        assert marker_position(TrackedMarker((225.5, 340), 296), node, 0.) is None
        # No distance read, no position
        assert marker_position(TrackedMarker((640, 300), 0), node, 0.) is None
        # The HUD distance is 3D: 712 m to 融冬湖·星脉节点 from 弗利斯城邦's landing, 99 m lower, is 705 m on the map
        player = marker_position(TrackedMarker((640, 300), 712), node, 0., height=-99.)
        assert abs(math.dist(player, node) - 705.1) < 0.1


class TestTrackButton:
    @image('map/track/detail_tracked.webp')
    def test_tracked_detail(self, main: UI):
        # The detail of 雾叶密林 once tracked: 取消追踪; 追踪 matches inside it too, the tracked state is read first
        from assets.map.bigmap.asset import BIGMAP_TRACK, BIGMAP_UNTRACK
        assert main.appear(BIGMAP_UNTRACK)
        assert main.appear(BIGMAP_TRACK)

    @image('map/bigmap/detail_locked.webp')
    def test_untracked_detail(self, main: UI):
        from assets.map.bigmap.asset import BIGMAP_TRACK, BIGMAP_UNTRACK
        assert not main.appear(BIGMAP_UNTRACK)
        assert main.appear(BIGMAP_TRACK)


class TestTrackedEdge:
    @image('map/track/bigmap_tracked_edge.webp')
    def test_edge(self, main: UI):
        # 融冬湖·星脉节点 tracked, off screen east of 弗利斯城邦's landing (12-04 01:11): pinned at the right edge
        from tasks.map.bigmap.track import bigmap_tracked_edge
        edge = bigmap_tracked_edge(main.device.image)
        assert edge is not None and abs(edge[0] - 1180) < 6 and abs(edge[1] - 205) < 8

    @image('map/track/bigmap_fog.webp')
    def test_no_edge(self, main: UI):
        # Nothing tracked: 丰饶谷地 is drawn, far from the edge
        from tasks.map.bigmap.track import bigmap_tracked_edge
        assert bigmap_tracked_edge(main.device.image) is None


class TestViewAngle:
    @pytest.mark.parametrize('back', [1., 1.5, 2., 3., 4., 5., 6.])
    def test_turning_to_a_near_place_settles(self, back):
        # A turn of the view by the angle, look again, until it is within 8 degrees (tasks/combat/marker_walk.py), with
        # the camera as far behind her as it is, or closer: a wall
        for metres in (0.8, 1.4, 2., 2.4, 3., 4., 6., 12.):
            for start in range(-60, 61, 10):
                left = float(start)
                for _ in range(8):
                    ahead, aside = metres * math.cos(math.radians(left)), metres * math.sin(math.radians(left))
                    if ahead + back <= 0.3:
                        break
                    angle = view_angle(640 + 623.5 * aside / (ahead + back), max(round(metres), 1))
                    if abs(angle) <= 8.:
                        break
                    left -= angle
                assert abs(angle) <= 8., (back, metres, start, left)

    def test_near_place(self):
        # 2 m from the chest of 20316 with the camera 1.2 m behind her, 11008 with 5.1 m (live)
        assert view_angle(554, 2) == pytest.approx(-15.7, abs=.2)
        assert view_angle(572, 2) == pytest.approx(-12.5, abs=.2)
        # From CAMERA_BACK on by the distance
        assert view_angle(848, 22) == pytest.approx(22.6, abs=.2)
