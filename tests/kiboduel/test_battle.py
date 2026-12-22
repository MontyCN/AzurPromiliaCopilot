from alasio.testing.screenshot import image

from assets.kiboduel.asset import (
    DUEL_CENTER_CHECK, DUEL_CHECK, DUEL_DEFEAT, DUEL_FIRST, DUEL_GOTO_MAP, DUEL_MAP_CHECK,
    DUEL_PAUSE, DUEL_RETRY, DUEL_VICTORY, DUEL_VICTORY_EXIT)
from tasks.base.page import page_duel_center, page_duel_map, page_duel_victory, page_main
from tasks.kiboduel.duel import hand_card, parse_level
from tasks.kiboduel.keywords import DuelArea, DuelStage
from tasks.kiboduel.kiboduel import KiboDuel
from tasks.kiboduel.plan import choose_stage, stage_of
from tasks.kiboduel.record import DuelRecord


class FakeFile:
    def __init__(self, data=None):
        self.data = data or {}

    def load(self):
        return dict(self.data)

    def save(self, data):
        self.data = data


class TestDuelBattleScreens:
    @image('kiboduel/first_pick.webp')
    def test_first_pick(self, main: KiboDuel):
        # 选择首发奇波: 6 trial kibo Lv.20, 蓬尾狐 Lv.70 and 菜鸡 Lv.56 added from the box
        assert main.appear(DUEL_FIRST)
        assert not main.appear(DUEL_PAUSE)
        assert main.duel_first_levels() == [20, 20, 20, 20, 20, 20, 70, 56]

    @image('kiboduel/battle_hand7.webp')
    def test_reserve_start(self, main: KiboDuel):
        # The first kibo on the field (one portrait), the 7 other cards in hand
        assert main.appear(DUEL_PAUSE)
        assert main.duel_reserve() == (1, 7)
        assert main.duel_result() == ''

    @image('kiboduel/battle_field0.webp')
    def test_reserve_field_empty(self, main: KiboDuel):
        # 我方场上已无可战斗奇波: no portrait, 5 cards in hand, 3 dim diamonds of the defeated kibo
        assert main.duel_reserve() == (0, 5)

    @image('kiboduel/victory.webp')
    def test_victory(self, main: KiboDuel):
        assert main.duel_result() == 'victory'
        assert main.appear(DUEL_VICTORY_EXIT)
        assert main.ui_get_current_page() == page_duel_victory
        assert page_duel_victory.links[page_main] == DUEL_VICTORY_EXIT

    @image('kiboduel/defeat.webp')
    def test_defeat_retry(self, main: KiboDuel):
        assert main.duel_result() == 'defeat'
        assert main.appear(DUEL_DEFEAT)
        assert main.appear(DUEL_RETRY)
        assert not main.appear(DUEL_VICTORY)


class TestDuelMap:
    @image('kiboduel/center.webp')
    def test_center(self, main: KiboDuel):
        assert main.appear(DUEL_CENTER_CHECK)
        assert main.appear(DUEL_GOTO_MAP)
        assert main.ui_get_current_page() == page_duel_center

    @image('kiboduel/map_tier1.webp')
    def test_map(self, main: KiboDuel):
        # 新芽山谷 level I after 燎焰 was beaten, 阿缇娜 selected (推荐训练家)
        assert main.appear(DUEL_MAP_CHECK)
        assert main.ui_get_current_page() == page_duel_map
        tier, rows = main.duel_map_rows()
        assert tier == 1
        assert rows == [('燎焰', True), ('阿缇娜', False), ('拉拉卡', False), ('尼多', False), ('拉凯', False)]

    @image('kiboduel/prep_ready.webp')
    def test_prep_not_center(self, main: KiboDuel):
        # The prep page title 奇波对决 is the start of 奇波对决中心
        assert main.appear(DUEL_CHECK)
        assert not main.appear(DUEL_CENTER_CHECK)
        assert not main.appear(DUEL_MAP_CHECK)


def test_parse_level():
    assert parse_level('Lv20') == 20
    assert parse_level('Ly 56') == 56
    assert parse_level('') == 0


def test_hand_geometry():
    # 7 cards from x 329 to 947, centred; 5 cards closer to the middle
    assert [x for x, _ in (hand_card(i, 7) for i in range(7))] == [329, 432, 535, 638, 741, 844, 947]
    assert hand_card(0, 1) == (638, 630)


def test_stage_data():
    stage = DuelStage.find(1001)
    assert stage.cn == '燎焰' and stage.tier == 1 and stage.trial
    assert stage.plane == 100000 and stage.region_exp == 30 and stage.kibo_exp == 700
    assert stage_of('燎焰', 1) == stage
    assert stage_of('燎焰', 8) == DuelStage.find(1079)
    # Region level rewards: 9 levels with 100 秘虹晶 each in both regions
    assert sum(a.crystals for a in DuelArea.instances.values()) == 1800


def test_choose_stage():
    record = DuelRecord(FakeFile())
    rows = [('燎焰', True), ('阿缇娜', False), ('拉拉卡', False), ('尼多', False), ('拉凯', False)]
    # All Lv.20 with the same loot: the lowest id
    assert choose_stage(rows, 1, record, now=0) == DuelStage.find(1002)
    # 阿缇娜 lost twice with the same deck: parked, the next one
    record.lost(1002, 180, now=0)
    assert choose_stage(rows, 1, record, now=0) == DuelStage.find(1002)
    record.lost(1002, 180, now=0)
    assert record.parked(1002, now=0)
    assert choose_stage(rows, 1, record, now=0) == DuelStage.find(1003)
    # A stronger deck read later, or a week later: tried again
    record.deck(200)
    assert not record.parked(1002, now=0)
    record.deck(180)
    assert not record.parked(1002, now=8 * 86400)
    # Won: forgotten
    record.won(1002)
    assert 1002 not in record.losses
    # Everything beaten
    assert choose_stage([(name, True) for name, _ in rows], 1, record, now=0) is None


class TestDuelRegion:
    @image('kiboduel/map_village_closed.webp')
    def test_map_closed(self, main: KiboDuel):
        # Level II in 夏露露村, no duelist selected: the return arrow and the emblem with its red dot show
        from assets.base.page.asset import MENU_BACK
        from assets.kiboduel.asset import DUEL_REGION_DOT
        assert main.appear(DUEL_MAP_CHECK)
        assert main.appear(MENU_BACK)
        assert main.appear(DUEL_REGION_DOT)
        tier, rows = main.duel_map_rows()
        # The left column scrolled, level II at its top: the level comes from the duelists
        assert tier == 2
        assert [name for name, _ in rows] == ['赤牙', '阿拿', '库库雅', '卡露缇', '帕其']

    @image('kiboduel/region_claim.webp')
    def test_claim(self, main: KiboDuel):
        from assets.kiboduel.asset import DUEL_REGION_CHECK, DUEL_REGION_CLAIM
        assert main.appear(DUEL_REGION_CHECK)
        assert main.appear(DUEL_REGION_CLAIM)


def test_tier_of():
    from tasks.kiboduel.plan import tier_of
    assert tier_of(['燎焰', '阿缇娜', '拉拉卡', '尼多', '拉凯']) == 1
    assert tier_of(['赤牙', '阿拿', '库库雅', '卡露缇', '帕其']) == 2
    assert tier_of([]) == 0


class TestDuelistAway:
    ROWS = [('金尼', True), ('赫露娅', False)]

    def test_absent_is_not_lost(self):
        from tasks.kiboduel.plan import blocked_duelists
        record = DuelRecord(FakeFile())
        record.absent(1019, now=0)
        assert not record.parked(1019, now=0)
        assert choose_stage(self.ROWS, 3, record, now=3600) is None
        assert blocked_duelists(self.ROWS, 3, record, now=3600) == [('赫露娅', 'away')]
        # The next day
        assert choose_stage(self.ROWS, 3, record, now=86400) == DuelStage.find(1019)
        # Three runs in a row: once a week
        record.absent(1019, now=86400)
        record.absent(1019, now=2 * 86400)
        assert record.away(1019, now=4 * 86400)
        assert not record.away(1019, now=10 * 86400)
        record.reached(1019)
        assert not record.away(1019, now=2 * 86400)

    def test_better_walk_looks_again(self, monkeypatch):
        from tasks.kiboduel import record as module
        record = DuelRecord(FakeFile())
        for _ in range(3):
            record.absent(1019, now=0)
        monkeypatch.setattr(module, 'WALK_VERSION', module.WALK_VERSION + 1)
        assert not record.away(1019, now=1)

    def test_old_file(self):
        # Before: a duelist not found was a loss to a deck nobody has, parked for a week
        file = FakeFile()
        file.save({'losses': {'1019': [2, 10 ** 6, 100], '1015': [2, 225, 100]}, 'power': 225})
        record = DuelRecord(file)
        assert not record.parked(1019, now=101)
        assert record.parked(1015, now=101)

    def test_blocked_by_a_loss(self):
        from tasks.kiboduel.plan import blocked_duelists
        record = DuelRecord(FakeFile())
        record.lost(1019, 225, now=0)
        record.lost(1019, 225, now=0)
        record.power = 225
        assert blocked_duelists(self.ROWS, 3, record, now=1) == [('赫露娅', 'lost')]
        assert blocked_duelists([('金尼', True)], 3, record, now=1) == []
