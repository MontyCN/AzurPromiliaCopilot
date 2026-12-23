import math

import pytest
from alasio.testing.screenshot import image

from module.config.config_file import ConfigFile
from tasks.map.control.waypoint import GotoController
from tasks.map.resource.resource import view_angle
from tasks.stroll.census import CENSUS_MERGE, Census
from tasks.stroll.stroll import Stroll


class FakeResult:
    def __init__(self, camera):
        self.camera = camera


class FakeMinimap:
    def __init__(self, plane, camera):
        self.plane = plane
        self.result = FakeResult(camera)


def census(tmp_path):
    return Census(ConfigFile('test', 'census', folder=str(tmp_path)))


def test_census(tmp_path):
    c = census(tmp_path)
    assert c.add(100000, 'chest', (10., 10.), now=100)
    # Seen again a few metres off: the same chest, its position the mean of the sightings
    assert not c.add(100000, 'chest', (10. + CENSUS_MERGE / 2, 10.), now=200)
    assert c.add(100000, 'chest', (10. + CENSUS_MERGE * 3, 10.), now=300)
    # A chest of the data merges by its object id and keeps its position
    assert c.add(100000, 'chest', (500., 500.), now=400, ref=123)
    assert not c.add(100000, 'chest', (540., 500.), now=500, ref=123)
    rows = c.rows(100000, 'chest')
    assert len(rows) == 3
    assert rows[0][1] == 10. + CENSUS_MERGE / 4 and rows[0][3:] == [100, 200, 2, 0]
    assert rows[2][1:] == [500., 500., 400, 500, 2, 123]
    assert c.rows(100000, 'chest', since=250) == rows[1:]
    assert c.rows(101000) == []
    c.save()
    assert census(tmp_path).rows(100000, 'chest') == rows


def test_special_kibo_near(tmp_path, monkeypatch):
    import module.config.config_file as config_file
    from tasks.stroll.census import PROTECTED_M, special_kibo_near
    c = census(tmp_path)
    c.add(100000, 'special_kibo', (100., 100.), now=1000)
    c.add(100000, 'rare_kibo', (300., 100.), now=2000)
    c.add(100000, 'chest', (100., 110.), now=3000)
    c.save()
    assert c.near(100000, (110., 100.), ('special_kibo',), PROTECTED_M)[:3] == ['special_kibo', 100., 100.]
    assert c.near(100000, (100., 100. + PROTECTED_M + 1), ('special_kibo',), PROTECTED_M) is None
    # A chest is no reason to keep away, a sighting older than `since` neither, another map neither
    assert c.near(100000, (100., 110.), ('rare_kibo',), PROTECTED_M) is None
    assert c.near(100000, (110., 100.), ('special_kibo',), PROTECTED_M, since=1500) is None
    assert c.near(101000, (110., 100.), ('special_kibo',), PROTECTED_M) is None
    # The check of the fight track, by config name: the nearest special or rare kibo, where, when last seen
    monkeypatch.setattr(config_file, 'ConfigFile', lambda config, name: ConfigFile(config, name, folder=str(tmp_path)))
    assert special_kibo_near('test', 100000, (290., 100.)) == ('rare_kibo', 300., 100., 2000)
    assert special_kibo_near('test', 100000, (110., 100.)) == ('special_kibo', 100., 100., 1000)
    assert special_kibo_near('test', 100000, (200., 100.)) is None
    assert special_kibo_near('test', 100000, (290., 100.), since=2500) is None


def test_data_chest():
    from tasks.map.route.objects import load_objects
    from tasks.stroll.stroll import data_chest
    row = load_objects(100000).rows('chest')[0]
    ref, position = data_chest(100000, (row[0] + 3., row[1] - 4.))
    assert ref == row[3] and position == (row[0], row[1])
    assert data_chest(100000, (row[0] + 30., row[1]))[0] in (0, *[r[3] for r in load_objects(100000).rows('chest')])
    assert data_chest(100000, (5000., 5000.)) == (0, (5000., 5000.))


class TestCensusLook:
    @image('stroll/census_chest.webp')
    def test_chest(self, main: Stroll, tmp_path):
        # A closed chest 16 m away on screen, left of the centre: placed by the camera of the view cone
        main.__dict__['minimap'] = FakeMinimap(100000, camera=0.)
        main.__dict__['stroll_census'] = census(tmp_path)
        main.stroll_plane_id = 100000
        main.stroll_census_look((0., 0.))
        rows = main.stroll_census.rows(100000, 'chest')
        assert len(rows) == 1
        _, x, z, *_, ref = rows[0]
        assert ref == 0
        assert math.hypot(x, z) == pytest.approx(16., abs=0.2)
        bearing = math.degrees(math.atan2(x, z))
        expected = GotoController.CONE_OFFSET + view_angle(338, 16)
        assert abs(bearing - expected) < 2.

    @image('chest/indicator.webp')
    def test_off_screen(self, main: Stroll, tmp_path):
        # The indicator at the edge with its arrow: no bearing, nothing recorded
        main.__dict__['minimap'] = FakeMinimap(100000, camera=0.)
        main.__dict__['stroll_census'] = census(tmp_path)
        main.stroll_plane_id = 100000
        main.stroll_census_look((0., 0.))
        assert main.stroll_census.rows(100000) == []

    @image('stroll/census_chest.webp')
    def test_no_camera(self, main: Stroll, tmp_path):
        main.__dict__['minimap'] = FakeMinimap(100000, camera=None)
        main.__dict__['stroll_census'] = census(tmp_path)
        main.stroll_plane_id = 100000
        main.stroll_census_look((0., 0.))
        assert main.stroll_census.rows(100000) == []

