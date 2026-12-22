import json
import os

import numpy as np
from alasio.testing.screenshot import image

from module.ocr.ocr import BoxedResult
from tasks.dungeon.double_drop import (
    DOUBLE_DROP_GROUPS,
    detect_double_drop_badge,
    double_drop_groups_for_stage,
    parse_double_drop_texts,
    pick_double_drop_stage,
    stage_supports_double_drop,
)
from tasks.dungeon.dungeon import Dungeon
from tasks.dungeon.keywords import DailyDungeon

EVENT_TABLE_PATH = '/root/AzurPromiliaData/output/tables-3325092/tables/event_staminachestup.json'


class TestDoubleDropMapping:
    def test_groups_cover_all_64_table_rows(self):
        assert set(DOUBLE_DROP_GROUPS.keys()) == {1000, 2000, 3000, 4000, 5000, 6000}
        total_rows = sum(len(g.event_dungeon_ids) for g in DOUBLE_DROP_GROUPS.values())
        assert total_rows == 64

        if os.path.exists(EVENT_TABLE_PATH):
            with open(EVENT_TABLE_PATH, encoding='utf-8') as f:
                rows = json.load(f)['rows']
            assert len(rows) == 64
            by_group = {}
            for row in rows:
                by_group.setdefault(row['groupId'], []).append(row)
            assert set(by_group.keys()) == set(DOUBLE_DROP_GROUPS.keys())
            for gid, grows in by_group.items():
                grp = DOUBLE_DROP_GROUPS[gid]
                assert grp.event_dungeon_ids == tuple(r['dungeonID'] for r in grows)
                assert grp.drop_up_ids == tuple(r['dropUp'] for r in grows)

    def test_all_mapped_stages_are_valid_daily_dungeons(self):
        valid_names = {d.name for d in DailyDungeon.all()}
        for grp in DOUBLE_DROP_GROUPS.values():
            assert grp.stages
            for name in grp.stages:
                assert name in valid_names
                assert DailyDungeon.find(name).tab == grp.tab

    def test_stage_supports_double_drop(self):
        gold = DailyDungeon.find('DailyDungeon_101')
        exp = DailyDungeon.find('DailyDungeon_102')
        weapon = DailyDungeon.find('DailyDungeon_301')

        assert stage_supports_double_drop(gold) is True
        assert stage_supports_double_drop('银光闪闪') is True
        assert stage_supports_double_drop('DailyDungeon_301') is True
        assert stage_supports_double_drop(gold.stage(1)) is True
        assert stage_supports_double_drop(3100) is True
        assert stage_supports_double_drop('NonExistentStage') is False

        # Scoped to active groups
        assert stage_supports_double_drop(gold, active_groups=[1000]) is True
        assert stage_supports_double_drop(exp, active_groups=[1000]) is False
        assert stage_supports_double_drop(exp, active_groups=[2000]) is True
        assert stage_supports_double_drop(exp, active_groups=[6000]) is True
        assert stage_supports_double_drop(weapon, active_groups=[5000]) is True
        assert stage_supports_double_drop(weapon, active_groups=[]) is False

        assert double_drop_groups_for_stage(gold) == (1000, 6000)
        assert double_drop_groups_for_stage(weapon) == (5000,)


class TestPickDoubleDropStage:
    def test_picks_matching_stage_with_remaining_cap(self):
        available = [
            DailyDungeon.find('DailyDungeon_101'),
            DailyDungeon.find('DailyDungeon_102'),
            DailyDungeon.find('DailyDungeon_301'),
        ]
        pick = pick_double_drop_stage([2000], available, daily_used=1, daily_cap=3)
        assert pick is not None
        assert pick.stage.name == 'DailyDungeon_102'
        assert pick.remaining == 2
        assert pick.group_id == 2000

    def test_preserves_caller_priority_order(self):
        # Preferred stage first wins when multiple stages are in the active group
        available = ['DailyDungeon_103', 'DailyDungeon_101', 'DailyDungeon_102']
        pick = pick_double_drop_stage([6000], available, daily_used=0, daily_cap=3)
        assert pick is not None
        assert pick.stage.name == 'DailyDungeon_103'
        assert pick.remaining == 3

    def test_returns_none_when_daily_cap_exhausted(self):
        available = [DailyDungeon.find('DailyDungeon_101')]
        assert pick_double_drop_stage([1000], available, daily_used=3, daily_cap=3) is None
        assert pick_double_drop_stage([1000], available, daily_used=4, daily_cap=3) is None
        assert pick_double_drop_stage([1000], available, daily_used=0, daily_cap=0) is None

    def test_returns_none_when_no_group_or_no_match(self):
        available = [DailyDungeon.find('DailyDungeon_101')]
        assert pick_double_drop_stage([], available) is None
        assert pick_double_drop_stage([5000], available) is None
        assert pick_double_drop_stage([9999], available) is None


class TestDoubleDropBadgeOcr:
    @image('dungeon/catalog.webp')
    def test_real_catalog_material_has_no_false_positive(self, main: Dungeon):
        badge = main.dungeon_double_drop_detect()
        assert badge.active is False

    @image('dungeon/catalog_boss.webp')
    def test_real_catalog_boss_has_no_false_positive(self, main: Dungeon):
        badge = main.dungeon_double_drop_detect()
        assert badge.active is False

    @image('dungeon/catalog_weapon.webp')
    def test_real_catalog_weapon_has_no_false_positive(self, main: Dungeon):
        badge = main.dungeon_double_drop_detect()
        assert badge.active is False

    def test_parse_active_double_drop_with_counter(self):
        results = [
            BoxedResult((120, 180, 220, 210), '双倍掉落', 0.99),
            BoxedResult((850, 290, 1040, 320), '双倍剩余次数：2/3', 0.98),
        ]
        badge = parse_double_drop_texts(results)
        assert badge.active is True
        assert badge.remaining == 2
        assert badge.total == 3
        assert badge.area == (120, 180, 220, 210)

    def test_parse_exhausted_counter_marks_inactive(self):
        results = [
            BoxedResult((850, 290, 1040, 320), '双倍剩余次数 0/3', 0.97),
        ]
        badge = parse_double_drop_texts(results)
        assert badge.active is False
        assert badge.remaining == 0
        assert badge.total == 3

    def test_parse_badge_without_counter(self):
        badge = parse_double_drop_texts(['双倍'])
        assert badge.active is True
        assert badge.remaining is None
        assert badge.total is None

    def test_detect_double_drop_badge_uses_ocr(self, monkeypatch):
        monkeypatch.setattr(
            'tasks.dungeon.double_drop.Ocr.detect_and_ocr',
            lambda self, image, direct_ocr=False: [
                BoxedResult((100, 150, 210, 185), '双倍 剩余次数 3/3', 0.99),
            ],
        )
        dummy = np.zeros((720, 1280, 3), dtype=np.uint8)
        badge = detect_double_drop_badge(dummy)
        assert badge.active is True
        assert badge.remaining == 3
        assert badge.total == 3


class TestDungeonDoubleDropPriority:
    def test_dungeon_prioritizes_double_drop_before_normal_stage(self, monkeypatch):
        from tests.dungeon.test_weekly import StubDungeon

        stub = StubDungeon(stamina=6)
        for grp in (stub.config.DungeonWeekWeapon, stub.config.DungeonWeekMaterial, stub.config.DungeonRunsToday,
                    stub.config.DungeonLossesToday, stub.config.PotionUsedToday, stub.config.DungeonWeeklyLosses,
                    stub.config.MainQuestWeek):
            monkeypatch.setattr(type(grp), 'update', lambda self: None)
        monkeypatch.setattr(StubDungeon, 'dungeon_weekly_reserve', lambda self: 0)

        prepare = StubDungeon.dungeon_prepare

        def track_prepare(self, dungeon, reserve):
            self._stage = dungeon.name
            return prepare(self, dungeon, reserve)

        monkeypatch.setattr(StubDungeon, 'dungeon_prepare', track_prepare)

        # Weekly already done; configured stage is DailyDungeon_101 (银光闪闪),
        # but active double-drop event is group 2000 (结晶萃取 DailyDungeon_102, cap 3)
        stub.config.MainQuestWeek.set(5)
        stub.config.DungeonWeekWeapon.set(5)
        stub.config.Dungeon.Stage = 'DailyDungeon_101'
        stub.dungeon_double_drop_groups = (2000,)
        stub.dungeon_double_drop_cap = 3
        stub.dungeon_double_drop_used = 0

        stub.run()

        # First 3 claims go to double-drop stage DailyDungeon_102, remaining 3 go to configured DailyDungeon_101
        assert stub.runs == [('DailyDungeon_102', 3), ('DailyDungeon_101', 3)]
        assert stub.dungeon_double_drop_used == 3
        assert stub.config.DungeonRunsToday.Value == 6
