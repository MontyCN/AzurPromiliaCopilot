import math
from types import SimpleNamespace

import pytest

from dev_tools.kiboduel_extract import places
from tasks.kiboduel.duel import CHASE_WAIT, ROW_OPEN
from tasks.kiboduel.keywords import DuelStage
from tasks.kiboduel.kiboduel import KiboDuel, SEARCH_SECONDS, TALK_THRESHOLD
from tasks.kiboduel.plan import is_row_of, stage_of, walker_points, walker_round
from tasks.map.route.walk import load_walk

LELAI = DuelStage.find(1068)
ANA = DuelStage.find(1010)
ADINA = DuelStage.find(1002)


class Seeker(KiboDuel):
    """
    Every walk arrives unless its position is in `closed`; `rows` says walk by walk if the row ended it, `talks` talk
    by talk what became of it: 'open', 'lost' (seen while standing there) or '' (no row)
    """

    def __init__(self, rows=(), talks=(), closed=()):
        self.rows, self.talks, self.closed = list(rows), list(talks), closed
        self.walks, self.looks, self.heights, self.limits = [], [], [], []
        self.seen_at = (9., 9.)
        self.minimap = SimpleNamespace(position=(0., 0.))

    def ui_page_appear(self, page):
        return False

    def nav_walk(self, plane):
        return None

    def world_goto(self, plane, position, threshold=None, height=None):
        assert self.duel_target is not None
        self.walks.append((position, threshold))
        self.heights.append(height)
        if self.rows and self.rows.pop(0):
            self.duel_seen, self.duel_seen_at = True, self.seen_at
            return False
        return position not in self.closed

    def duel_talk(self, name=None, timeout=30, gait='', limit=None):
        # The rows of other walks are nothing to stop at
        assert self.duel_target is None
        self.looks.append((timeout, gait))
        self.limits.append(limit)
        result = self.talks.pop(0) if self.talks else ''
        self.duel_row_seen = bool(result)
        return result == 'open'


class Ground:
    """Points 0 and 1 are on the same ground, 2 is behind a wall; there is a second level under point 1"""
    mesh = SimpleNamespace(candidates=lambda p: [0, 1], contains=lambda t, p: t == 0 or p == (10., 0.),
                           height=lambda t, p: 5. - 3 * t)

    def plan(self, a, b, heights=None):
        return SimpleNamespace(points=[(50., 50.), b] if (0., 20.) in (a, b) else [b])


class TestWalker:
    def test_round(self):
        # 51 m and three stops
        assert walker_round(LELAI) == 126

    def test_points(self):
        stage = SimpleNamespace(positions=((0., 20.), (10., 0.), (0., 0.)), heights=(5., 5., 5.))
        assert [p for p, _ in walker_points(stage, Ground())] == [(0., 0.), (10., 0.), (0., 20.)]
        assert [p for p, _ in walker_points(stage, None)] == list(stage.positions)

    def test_lelai(self):
        # Her first point is cut off from the others by a ledge, the second has a level under it (live 12-23)
        points = [p for p, _ in walker_points(LELAI, load_walk(LELAI.plane))]
        assert points == [LELAI.positions[2], LELAI.positions[1], LELAI.positions[0]]


class TestReach:
    def test_walker_waited_for(self):
        # Not where the map shows her: at one of her points for a whole round, then at the next
        main = Seeker(talks=['', 'open'])
        assert main.duel_reach(LELAI, located=(43.3, 814.1))
        assert [p for p, _ in main.walks] == list(LELAI.positions[:2])
        assert main.looks == [(walker_round(LELAI), 'walk')] * 2

    def test_walker_ran_past(self):
        # The row ended the walk but is gone once she stands: back to where it was, a longer look
        main = Seeker(rows=[True], talks=['', 'open'])
        assert main.duel_reach(LELAI)
        assert main.walks == [(LELAI.positions[0], TALK_THRESHOLD), ((9., 9.), 1.)]
        # How high she was there is not known
        assert main.heights == [LELAI.heights[0], None]

    @pytest.mark.parametrize('stage', [LELAI, ADINA])
    def test_row_seen_at_no_known_position(self, stage):
        # Talked to all the same; there is no way back to it
        main = Seeker(rows=[True], talks=['open'])
        main.seen_at = None
        assert main.duel_reach(stage) and len(main.walks) == 1
        main = Seeker(rows=[True], talks=['', 'open'])
        main.seen_at = None
        assert main.duel_reach(stage)
        assert len(main.walks) == 2 and (9., 9.) not in [p for p, _ in main.walks]

    def test_walker_left(self):
        # She went away under the taps: on to her next point
        main = Seeker(rows=[True], talks=['lost', 'open'])
        assert main.duel_reach(LELAI)
        assert [p for p, _ in main.walks] == list(LELAI.positions[:2])

    def test_walker_comes_by_again(self):
        # Seen at one point only: waited for there once more, not at the points without him
        main = Seeker(rows=[True], talks=['lost'])
        assert not main.duel_reach(LELAI)
        walked = [p for p, _ in main.walks]
        assert walked == [*LELAI.positions, LELAI.positions[0]]
        main = Seeker()
        assert not main.duel_reach(LELAI)
        assert [p for p, _ in main.walks] == list(LELAI.positions)
        # Only there: not at a point not reached after it, nor for the row of the duelist before
        main = Seeker(talks=['lost'], closed=LELAI.positions[1:])
        assert not main.duel_reach(LELAI)
        assert [p for p, _ in main.walks] == [*LELAI.positions, LELAI.positions[0]]
        main = Seeker(closed=LELAI.positions)
        main.duel_row_seen = main.duel_seen = True
        assert not main.duel_reach(LELAI)
        assert [p for p, _ in main.walks] == list(LELAI.positions)

    def test_walker_out_of_reach(self):
        main = Seeker(closed=LELAI.positions)
        assert not main.duel_reach(LELAI)
        assert len(main.walks) == len(LELAI.positions) and main.looks == []

    def test_runner(self):
        main = Seeker(talks=['', 'open'])
        assert main.duel_reach(ANA)
        assert [p for p, _ in main.walks] == [ANA.positions[0], ANA.positions[4]]
        assert main.looks == [(CHASE_WAIT, 'run')] * 2
        # The far side of his path is 9 m lower
        assert main.heights == [ANA.heights[0], ANA.heights[4]] and main.heights[0] - main.heights[1] > 5

    def test_talk_within_the_search(self, monkeypatch):
        now = [1000.]
        monkeypatch.setattr('alasio.base.timer.time.perf_counter', lambda: now[0])
        main = Seeker()
        talk = main.duel_talk

        def slow(*args, **kwargs):
            now[0] += 170
            return talk(*args, **kwargs)
        main.duel_talk = slow
        assert not main.duel_reach(ANA)
        assert main.limits == [SEARCH_SECONDS, SEARCH_SECONDS - 170]
        now[0] += SEARCH_SECONDS
        assert main.duel_search_left() == ROW_OPEN

    def test_standing(self):
        main = Seeker(talks=['', 'open'])
        assert main.duel_reach(ADINA)
        (first, near), (second, _) = main.walks
        assert first == ADINA.position and near == TALK_THRESHOLD
        assert 0 < math.dist(first, second) < 3

    @pytest.mark.parametrize('off, first', [(3, False), (12, True), (40, False)])
    def test_standing_on_the_map(self, off, first):
        x, z = ADINA.position
        main = Seeker(talks=['open'])
        assert main.duel_reach(ADINA, located=(x + off, z))
        assert main.walks[0][0] == ((x + off, z) if first else (x, z))


class TestRowName:
    # The CN readings of 12-20 to 12-24 first, the ones with 尔, 块 and an empty name are made up like the JP ones
    @pytest.mark.parametrize('text, cn', [
        ('奇波对决·媞拉', '媞菈'), ('奇波对决·媞', '媞菈'), ('奇波对决·媞拉媞拉', ''), ('奇波对决·铁牙2', '铁牙'),
        ('奇波对决吉恩', '吉恩'), ('奇波对块·吉恩', '吉恩'), ('奇波对决·佩姬', '佩姬'), ('奇波对决·伊迪斯', '伊迪斯'),
        ('奇波对决·拉姆', '拉姆'), ('奇波对决·莱尔', '莱尔'), ('奇波对决·克莱尔', '克莱尔'),
        # Two duelists are one character off, or none is there
        ('奇波对决·拉', ''), ('奇波对决·牙', ''), ('奇波对决', ''), ('', ''),
        ('キボファイト・ティラ', '媞菈'), ('キボファイト・アン', '安安'), ('キボファイト・アンビ', '安比'),
        ('キボファイト・バーナピー', '巴纳比'),
        # Those of the quests are somebody else
        ('奇波对决·忒拉拉', ''), ('キボファイト・テララ', ''), ('キボファイト・ルルカ', ''),
    ])
    def test_row(self, text, cn):
        names = {stage.cn for stage in DuelStage.instances.values() if is_row_of(text, stage)}
        assert names == ({cn} if cn else set())

    def test_every_name(self):
        for stage in DuelStage.instances.values():
            for head, name in (('奇波对决·', stage.cn), ('キボファイト・', stage.jp)):
                assert is_row_of(head + name, stage), name

    def test_map(self):
        # The map read 媞拉 as well, once in three looks
        assert stage_of('媞拉', 5) is DuelStage.find(1014)
        assert stage_of('AE', 5) is None and stage_of('1', 5) is None


class TestPlaces:
    POINTS = [dict(sceneId=101, commonTag=tag, position=position) for tag, position in
              [(7, '10|1|0'), (7, '30|2|0'), (8, '1|1|1'), (9, '0|1|0.5')]]
    TREES = {5: dict(path='Config/bevtree_npc_move_05.asset', paramInt='pathId#3|MoveType#1')}

    def stands(self, tree, tag='7', scene=101):
        row = dict(position='28|0|0', aiTree=tree, commonTag=tag)
        return places(row, scene, self.POINTS, {3: '1#5#2|3#6#4'}, self.TREES)

    def test_walks_between_points(self):
        # The point next to where he is born first; x, z, height
        assert self.stands(14) == ('walk', [(30., 0., 2.), (10., 0., 1.)])

    def test_one_point(self):
        assert self.stands(14, tag='9') == ('', [(0., .5, 1.)])

    def test_no_point_of_his(self):
        for kwargs in (dict(tag=''), dict(tag='1|2'), dict(scene=100)):
            assert self.stands(14, **kwargs) == ('', [(28., 0., 0.)])
        assert self.stands(0) == ('', [(28., 0., 0.)])

    def test_runs_along_a_path(self):
        assert self.stands(5) == ('run', [(1., 2., 5.), (3., 4., 6.)])


def test_movers():
    movers = {s.cn: s.gait for s in DuelStage.instances.values() if s.kind == 'region' and s.gait}
    assert movers == {'莱拉伊': 'walk', '蒂莫': 'walk', '巴纳比': 'walk', '学徒奥利弗': 'walk', '阿拿': 'run'}
    for stage in DuelStage.instances.values():
        assert stage.position == stage.positions[0] and len(stage.heights) == len(stage.positions)
        assert stage.gait == '' or len(stage.positions) > 1
