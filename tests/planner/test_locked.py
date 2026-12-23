"""
A stage of 日常委托 counts for an item only at a difficulty that is open. 12-23: the plan asked for 凋零的挽歌 IV with
only I open, the claim went to I which gives neither 断空凶翼·辉 nor ·耀; and 角斗尖刺·耀 was planned at 无惧之战砧 with
II open, which gives ·辉 only.
"""
import numpy as np
import pytest
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from tasks.combat.tiers import TierMemory
from tasks.dungeon.dungeon import DIFFICULTY_NAMES, Dungeon
from tasks.dungeon.keywords import DailyDungeon
from tasks.item.keywords import Item
from tasks.planner import dungeon as planner_dungeon
from tasks.planner.farm import daily_sources, farm_next, fight_difficulty, locked_text, sources_of, stage_opened
from tasks.planner.model import Need, Plan, item_text
from tasks.planner.report import locked_lines, unfarmable

ANVIL = DailyDungeon.find('无惧之战砧')
SILVER = DailyDungeon.find('银光闪闪')


def drop(stage, difficulty, index=1):
    """The boss material a difficulty gives first"""
    table, ident, _ = stage.stage(difficulty).rewards[index]
    return table, ident


SPIKE_2, SPIKE_3 = drop(ANVIL, 2), drop(ANVIL, 3)


def need(item, amount=1):
    return Need(item=item, amount=amount, owner='源千代', part='star', weight=1., short=amount)


def opened(**stages):
    """dungeon_open() of a catalog: {'d201': 2}, None for a stage not looked at"""
    return lambda stage: stages.get(f'd{stage.id}')


class TestSources:
    def test_items(self):
        assert [item_text(i) for i in (SPIKE_2, SPIKE_3)] == ['角斗尖刺·辉', '角斗尖刺·耀']

    def test_open_only(self):
        # 星识等级 56 alone opens IV; with II open on the catalog it is II
        assert fight_difficulty(ANVIL, 56) == 4
        assert fight_difficulty(ANVIL, 56, top=2) == 2
        assert fight_difficulty(ANVIL, 15, top=2) == 1

    def test_locked_item(self):
        # 无惧之战砧 II open: ·耀 comes from III, once II is cleared: 2 x 30 stamina
        srcs = daily_sources(56, top=opened(d201=2))
        assert [(s.stage, s.difficulty, s.through, s.cost) for s in sources_of(SPIKE_3, srcs)][0] == (ANVIL, 3, 2, 60)
        assert all(s.through for s in sources_of(SPIKE_3, srcs))
        source, _, _ = farm_next(srcs, [need(SPIKE_3)], stamina=240)
        assert (source.stage, source.fight) == (ANVIL, 2)
        assert locked_text(source) == '无惧之战砧 III (locked, clear II first)'

    def test_open_item_stays_open(self):
        # ·辉 is given by II itself: no locked difficulty for it
        srcs = daily_sources(56, top=opened(d201=2))
        source, _, _ = farm_next(srcs, [need(SPIKE_2)], stamina=240)
        assert (source.stage, source.difficulty, source.through) == (ANVIL, 2, 0)

    def test_first_need_first(self):
        # What is open and short is not put behind an unlock of a later need
        needs = [need(SPIKE_2), need(SPIKE_3)]
        needs[1].weight = 0.1
        source, _, _ = farm_next(daily_sources(56, top=opened(d201=2)), needs, stamina=240)
        assert source.through == 0

    def test_limits_of_the_player(self):
        # The difficulty chosen, a lost one and 星识等级 are no clears: nothing is offered through them
        for kwargs in ({'difficulty': 'II'}, {'cap': lambda stage: 2}):
            assert sources_of(SPIKE_3, daily_sources(56, top=opened(d201=2), **kwargs)) == []
        assert sources_of(SPIKE_3, daily_sources(39, top=opened(d201=2))) == []

    def test_named(self):
        plan = Plan(player_level=56, needs=[need(SPIKE_3)])
        srcs = daily_sources(56, top=opened(d201=2))
        assert locked_lines(plan, srcs) == ['角斗尖刺·耀: 无惧之战砧 III (locked, clear II first)']
        # Behind 星识等级: named with what it waits for
        plan = Plan(player_level=39, needs=[need(SPIKE_3)])
        srcs = daily_sources(39, top=opened(d201=2))
        assert unfarmable(plan, srcs) == {'角斗尖刺·耀': 1}
        assert locked_lines(plan, srcs) == ['角斗尖刺·耀: 无惧之战砧 III (星识等级 40)']
        # Open: nothing to say
        plan = Plan(player_level=56, needs=[need(SPIKE_3)])
        assert locked_lines(plan, daily_sources(56, top=opened(d201=3))) == []


class TestMemory:
    def test_open(self, tmp_path):
        tiers = TierMemory(Config('template'), folder=str(tmp_path))
        # Never looked at: a win alone does not tell the highest one (千锤百炼 II won with V open)
        tiers.won('dungeon:201', 1)
        assert tiers.opened('dungeon:201') is None
        tiers.mark_open('dungeon:201', 2)
        assert TierMemory(Config('template'), folder=str(tmp_path)).opened('dungeon:201') == 2
        # A win opens the next one, one below changes nothing, the page has the last word
        tiers.won('dungeon:201', 2)
        assert tiers.opened('dungeon:201') == 3
        tiers.won('dungeon:201', 1)
        assert tiers.opened('dungeon:201') == 3
        assert tiers.clear_opens('dungeon:201')
        # II won and III still locked: another clear of II does not open it. I read as the highest is a misread
        tiers.mark_open('dungeon:201', 2)
        assert tiers.opened('dungeon:201') == 2 and not tiers.clear_opens('dungeon:201')
        tiers.mark_open('dungeon:201', 1)
        assert tiers.opened('dungeon:201') == 2


    def test_level_passed_since(self, tmp_path):
        # II won and III locked at 星识等级 39, it needs 40: at 56 the lock may be gone, the page is asked again
        tiers = TierMemory(Config('template'), folder=str(tmp_path))
        tiers.won('dungeon:201', 2)
        tiers.mark_open('dungeon:201', 2, 39)

        def srcs(level):
            return daily_sources(level, top=lambda stage: stage_opened(tiers, stage, level),
                                 way=lambda stage: tiers.clear_opens(f'dungeon:{stage.id}'))
        assert stage_opened(tiers, ANVIL, 39) == 2
        assert sources_of(SPIKE_3, srcs(39)) == []
        assert stage_opened(tiers, ANVIL, 56) is None
        found = sources_of(SPIKE_3, srcs(56))
        assert found and all(source.stage is ANVIL and not source.through for source in found)
        # Looked at again at 56 and still locked: it waits for something else
        tiers.mark_open('dungeon:201', 2, 56)
        assert stage_opened(tiers, ANVIL, 56) == 2
        assert sources_of(SPIKE_3, srcs(56)) == []
        # III open: IV needs 50, V 60
        tiers.mark_open('dungeon:201', 4, 56)
        assert stage_opened(tiers, ANVIL, 59) == 4
        assert stage_opened(tiers, ANVIL, 60) is None


class Catalog(Dungeon):
    """The catalog with the difficulties open in `page`, every fight is won and gives what the data says"""

    def __init__(self, page, folder):
        super().__init__(config=Config('template', task='Dungeon'),
                         device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        self.dungeon_tiers = TierMemory(self.config, folder=str(folder))
        self.page = page
        self.fought = []
        self.stamina = 240
        # The bar stands still, and a clear opens the next difficulty
        self.stands = self.opens = True

    def dungeon_stage_set(self, dungeon, skip_first_screenshot=True):
        self.stage = dungeon
        return True

    def difficulty_wait(self, get_bar, timeout=6):
        self.difficulty_stood = self.stands
        return None, self.page.get(self.stage.id, 1) if self.stands else 1

    def difficulty_set(self, bar, difficulty, lower=0, skip_first_screenshot=True):
        return difficulty

    def dungeon_prepare(self, dungeon, reserve):
        selected = self.dungeon_select(dungeon)
        return selected and (*selected, 30)

    def combat(self, cost, limit=0, reserve=0, claim=True):
        difficulty = DIFFICULTY_NAMES.index(self._dungeon_target_difficulty or 'I') + 1
        self.stamina -= cost
        self.fought.append((self.stage.cn, difficulty))
        self.combat_claimed = self.combat_done = 1
        self.combat_defeated = False
        self.combat_result = 'won'
        # A clear opens the next difficulty
        if self.opens:
            self.page[self.stage.id] = max(self.page.get(self.stage.id, 1), difficulty + 1)
        return 1

    def dungeon_week_counter(self, stage):
        return None

    def potion_run(self, need):
        return 0

    def dungeon_potion_left(self):
        return False

    def ui_ensure(self, page, *args, **kwargs):
        pass

    def stamina_get(self, *args, **kwargs):
        return self.stamina


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    def build(page, needs, stamina=240):
        main = Catalog(page, tmp_path)
        main.stamina = stamina
        plan = Plan(player_level=56, needs=needs)
        monkeypatch.setattr(planner_dungeon, 'plan_load', lambda config: plan)
        monkeypatch.setattr(planner_dungeon, 'plan_save', lambda config, plan: None)
        return main, plan
    return build


class TestRun:
    def test_opens_the_way(self, catalog):
        # Nothing known of the catalog: IV is asked, II is open. No claim is spent before the plan is asked again
        main, plan = catalog({201: 2}, [need(SPIKE_3)], stamina=60)
        main.dungeon_auto_run(reserve=0)
        assert main.fought == [('无惧之战砧', 2), ('无惧之战砧', 3)]
        assert plan.shortfall() == {}

    def test_never_fights_for_what_is_not_given(self, catalog):
        # 12-23: 凋零的挽歌 with only I open and ·辉 short: I to open II, II gives it
        wither = DailyDungeon.find('凋零的挽歌')
        main, plan = catalog({}, [need(drop(wither, 2))], stamina=60)
        main.dungeon_auto_run(reserve=0)
        assert main.fought == [('凋零的挽歌', 1), ('凋零的挽歌', 2)]
        assert plan.shortfall() == {}

    def test_known_page_is_not_asked_twice(self, catalog):
        main, _ = catalog({201: 2}, [need(SPIKE_3)])
        main.dungeon_tiers.mark_open('dungeon:201', 2, 56)
        stage, runs = main.dungeon_auto_next()
        assert (stage, runs, main.dungeon_auto_difficulty) == (ANVIL, 1, 'II')

    def test_page_that_never_opens(self, catalog, monkeypatch):
        # Whatever the memory says, a locked difficulty is asked twice at most and the day goes on without it
        main, _ = catalog({201: 2}, [need(SPIKE_3)], stamina=30)
        monkeypatch.setattr(main, 'dungeon_open', lambda stage: None)
        assert main.dungeon_auto_run(reserve=0) != 'lost'
        assert main.fought == [('银光闪闪', 1)]

    def test_level_passed_since(self, catalog):
        # Looked at with 39, II won: at 56 the page is asked, shows III open, and III is fought
        main, plan = catalog({201: 3}, [need(SPIKE_3)], stamina=30)
        main.dungeon_tiers.won('dungeon:201', 2)
        main.dungeon_tiers.mark_open('dungeon:201', 2, 39)
        main.dungeon_auto_run(reserve=0)
        assert main.fought == [('无惧之战砧', 3)]
        assert plan.shortfall() == {}

    def test_clear_that_opens_nothing(self, catalog):
        # II cleared and III still locked: II is not cleared again for it, the stamina goes on
        main, _ = catalog({201: 2}, [need(SPIKE_3)], stamina=60)
        main.opens = False
        assert main.dungeon_auto_run(reserve=0) != 'lost'
        assert main.fought == [('无惧之战砧', 2), ('银光闪闪', 1)]

    def test_bar_that_moves(self, catalog):
        # The bar never stood still: nothing is known of its locks, VI open is not remembered as I
        main, _ = catalog({102: 6}, [need(SPIKE_3)])
        main.dungeon_tiers.mark_open('dungeon:102', 6)
        main.stands = False
        main.stage = DailyDungeon.find(102)
        main.dungeon_difficulty_top(main.stage, 'highest')
        assert main.dungeon_tiers.opened('dungeon:102') == 6


def test_item_keyword():
    assert Item.find(SPIKE_3[1]).cn == '角斗尖刺·耀'
