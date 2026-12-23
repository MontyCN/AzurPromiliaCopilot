import math

import pytest
from alasio.testing.screenshot import image

from tasks.story.marker import QuestMarker, quest_marker, quest_markers
from tasks.story.story import StoryQuest


class TestMarker:
    @image('story/marker_ahead.webp')
    def test_ahead(self, main: StoryQuest):
        # 寻找可疑的营地 784 m away, a little left of the centre
        marker = quest_marker(main.device.image)
        assert marker.distance == 784
        assert marker.point == pytest.approx((445, 321), abs=4)
        assert marker.side == ''
        # 17.4 degrees: 195 px at the focal length of the camera
        assert -19 < marker.bearing < -15

    @image('story/marker_right.webp')
    def test_out_of_view(self, main: StoryQuest):
        # The target out of view on the right: the star held at the right edge with a chevron, 687 m
        marker = quest_marker(main.device.image)
        assert marker.distance == 687
        assert marker.held
        assert marker.side == 'right'
        assert marker.bearing == pytest.approx(90, abs=8)

    @image('story/marker_low.webp')
    def test_held_behind_right(self, main: StoryQuest):
        # Low on the right next to the skill cluster with a chevron, 809 m: held on the ellipse, right and behind
        marker = quest_marker(main.device.image)
        assert marker.distance == 809
        assert marker.held
        assert marker.side == 'right'
        assert 105 < marker.bearing < 130

    @image('story/marker_four.webp')
    def test_four_targets(self, main: StoryQuest):
        # 在客厅中四处走走 0/4 inside 弗利斯领主家 (live 12-04): a star per target, the nearest is walked to first
        assert sorted(m.distance for m in quest_markers(main.device.image)) == [14, 25, 40, 45]
        assert quest_marker(main.device.image).distance == 14

    @image('base/world_night.webp')
    def test_journey_marker(self, main: StoryQuest):
        # The gold marker of a 旅途 quest (战胜铁鬃霸主, 195m) is not the main story's star
        assert quest_marker(main.device.image) is None

    @image('base/world_day.webp')
    def test_none(self, main: StoryQuest):
        assert quest_marker(main.device.image) is None

    @image('story/dialogue.webp')
    def test_dialogue(self, main: StoryQuest):
        assert quest_marker(main.device.image) is None

    @image('story/marker_near.webp')
    def test_near_over_tracker(self, main: StoryQuest):
        # 带驮驮龙回去 at night, 10 m: drawn over the quest tracker's text, its glow broken into pieces (live 12-04)
        marker = quest_marker(main.device.image)
        assert marker.distance == 10
        assert marker.point == pytest.approx((273, 294), abs=4)
        assert marker.side == '', 'on screen, not held at an edge'
        # 10 m off, she stands before the camera: 30 degrees for the camera, 45 for her
        assert -48 < marker.bearing < -42


def test_held_ellipse():
    # Stars of the live walk of 12-04 that took the distance from 86 m to 122 m: held low in the middle, behind
    for point, bearing in (((800, 542), 157), ((725, 556), 168), ((669, 560), 176)):
        marker = QuestMarker(point=point, distance=100)
        assert marker.held, point
        assert marker.bearing == pytest.approx(bearing, abs=4), point
    # On the view: ahead, up a slope, near on the ground ahead
    assert not QuestMarker(point=(445, 321), distance=784).held
    assert not QuestMarker(point=(404, 148), distance=300).held
    assert not QuestMarker(point=(700, 550), distance=3).held
    # Held at the top, three views of 12-04 from one place at a target 95 right, 55 left and 20 degrees right of them
    for point, bearing in (((957, 175.5), 50), ((369, 149.5), -41), ((753.5, 102), 16)):
        marker = QuestMarker(point=point, distance=270)
        assert marker.held, point
        assert marker.bearing == pytest.approx(bearing, abs=3), point
    # 10 m behind, held low in the middle inside 弗利斯领主家 (live 12-04): behind, not ahead
    behind = QuestMarker(point=(566, 556), distance=10)
    assert behind.held and abs(behind.bearing) > 150
    # Near at a side edge while following an NPC (live 12-04): held, the bearing is its side
    near = QuestMarker(point=(1054, 314), distance=5)
    assert near.held and near.side == 'right' and near.bearing == pytest.approx(90, abs=5)
    assert QuestMarker(point=(445, 321), distance=784).bearing == pytest.approx(-17.4, abs=2)


class TestMinimapStar:
    @image('story/manor_hall.webp')
    def test_in_reach(self, main: StoryQuest):
        # Inside 弗利斯领主家 the target 17 m off: its star within the minimap's rim, in its yellow glow
        from tasks.story.marker import minimap_stars
        stars = minimap_stars(main.device.image)
        assert len(stars) == 1
        assert stars[0].point == pytest.approx((101, 101), abs=2)
        assert not stars[0].held

    @image('story/tracker_bright.webp')
    def test_held(self, main: StoryQuest):
        # 60 m off in 弗利斯城: held at the rim, its direction only
        from tasks.story.marker import minimap_stars
        stars = minimap_stars(main.device.image)
        assert [s.held for s in stars] == [True]
        assert stars[0].point == pytest.approx((175, 81), abs=2)

    @image('story/marker_four.webp')
    def test_several(self, main: StoryQuest):
        from tasks.story.marker import minimap_stars
        assert len(minimap_stars(main.device.image)) >= 2

    @image('base/world_day.webp')
    def test_world(self, main: StoryQuest):
        # Whatever the minimap shows here, no star at its centre (the player's arrow)
        from tasks.map.resource.const import MINIMAP_CENTER
        from tasks.story.marker import minimap_stars
        for star in minimap_stars(main.device.image):
            assert math.dist(star.point, MINIMAP_CENTER) >= 10


def test_star_world():
    # A star 12 px right of the player on a minimap of 1.206 px/m: 10 m east
    from tasks.map.minimap.minimap import MinimapTracker
    from tasks.story.marker import MinimapStar, star_world
    tracker = MinimapTracker()
    tracker.set_plane(101000, position=(200., 700.))
    tracker.position = (200., 700.)
    star = MinimapStar(point=(145, 114), similarity=1., held=False)
    x, z = star_world(tracker, star)
    assert math.dist((x, z), (200., 700.)) == pytest.approx(math.hypot(*star.offset) / tracker.map.px_per_m, abs=0.1)
