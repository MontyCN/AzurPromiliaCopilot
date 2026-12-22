import numpy as np
import pytest
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from module.ocr.ocr import BoxedResult
from tasks.combat.combat import Combat
from tasks.combat.stamina import (
    CHEST_MULTI_AREA,
    CHEST_MULTI_BUTTON,
    CHEST_MULTI_MAX,
    CHEST_MULTI_OPTIONS_AREA,
    parse_chest_multiplier,
)
from tasks.dungeon.dungeon import Dungeon
from tasks.dungeon.keywords import DailyDungeon


class TestChestMultiplierOcr:
    @image('combat/chest.webp')
    def test_daily_chest_reads_1x(self, main: Combat):
        assert main.chest_get_multiplier() == 1

    @image('combat/chest_dark.webp')
    def test_daily_chest_dark_reads_1x(self, main: Combat):
        assert main.chest_get_multiplier() == 1

    @image('weekly/chest.webp')
    def test_weekly_chest_reads_none(self, main: Combat):
        assert main.chest_get_multiplier() is None

    @image('weekly/chest.webp')
    def test_weekly_chest_set_multiplier_is_noop(self, main: Combat):
        # Weekly boss has no multiplier selector: must return None immediately without clicking
        assert main.chest_set_multiplier(3) is None
        assert main.device.clicks == []

    @image('combat/chest.webp')
    def test_daily_chest_already_at_target_no_click(self, main: Combat):
        assert main.chest_set_multiplier(1) == 1
        assert main.device.clicks == []

    @pytest.mark.parametrize('text,expected', [
        ('消耗1倍领取', 1),
        ('消耗 1 倍领取', 1),
        ('消耗2倍领取', 2),
        ('消耗 3 倍领取', 3),
        ('消耗l倍领取', 1),
        ('消耗I倍领取', 1),
        ('2倍领取', 2),
        ('3倍领', 3),
        ('1倍消費」て受', 1),
        ('3倍消費して受取', 3),
        ('消耗0倍领取', None),
        ('消耗4倍领取', None),
        ('消耗12倍领取', None),
        ('', None),
        ('V', None),
        ('领取结算', None),
    ])
    def test_parse_chest_multiplier(self, text, expected):
        assert parse_chest_multiplier(text) == expected


class TestMultiplierCappingMath:
    def _make_combat(self, max_mult=3, reserve=0, limit=0, done=0):
        c = Combat(config=Config('template', task='Dungeon'),
                   device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        c.combat_chest_multiplier = max_mult
        c.combat_reserve = reserve
        c.combat_limit = limit
        c.combat_done = done
        return c

    def test_full_stamina_no_limit(self):
        c = self._make_combat(max_mult=3)
        assert c.combat_chest_target_multiplier(resource=251, base_cost=30) == 3

    def test_capped_by_desired_multiplier(self):
        c = self._make_combat(max_mult=2)
        assert c.combat_chest_target_multiplier(resource=251, base_cost=30) == 2

    def test_default_multiplier_always_1(self):
        c = self._make_combat(max_mult=1)
        assert c.combat_chest_target_multiplier(resource=251, base_cost=30) == 1

    def test_oversized_multiplier_clamped_to_max(self):
        c = self._make_combat(max_mult=9)
        assert c.combat_chest_target_multiplier(resource=300, base_cost=30) == CHEST_MULTI_MAX

    def test_capped_by_affordable_stamina(self):
        c = self._make_combat(max_mult=3)
        assert c.combat_chest_target_multiplier(resource=89, base_cost=30) == 2
        assert c.combat_chest_target_multiplier(resource=59, base_cost=30) == 1
        assert c.combat_chest_target_multiplier(resource=30, base_cost=30) == 1

    def test_respects_stamina_reserve(self):
        c = self._make_combat(max_mult=3, reserve=50)
        # 100 - 50 = 50 -> only 1x affordable without eating into reserve
        assert c.combat_chest_target_multiplier(resource=100, base_cost=30) == 1
        # 110 - 50 = 60 -> 2x affordable leaving 50 reserve
        assert c.combat_chest_target_multiplier(resource=110, base_cost=30) == 2
        # 140 - 50 = 90 -> 3x affordable leaving 50 reserve
        assert c.combat_chest_target_multiplier(resource=140, base_cost=30) == 3

    def test_capped_by_remaining_runs(self):
        c = self._make_combat(max_mult=3, limit=5, done=0)
        assert c.combat_chest_target_multiplier(resource=251, base_cost=30) == 3
        c.combat_done = 3
        assert c.combat_chest_target_multiplier(resource=251, base_cost=30) == 2
        c.combat_done = 4
        assert c.combat_chest_target_multiplier(resource=251, base_cost=30) == 1

    def test_never_below_one_when_limit_reached_or_resource_unknown(self):
        c = self._make_combat(max_mult=3, limit=1, done=1)
        assert c.combat_chest_target_multiplier(resource=251, base_cost=30) == 1
        assert c.combat_chest_target_multiplier(resource=None, base_cost=30) == 1
        assert c.combat_chest_target_multiplier(resource=10, base_cost=30) == 1


class TestDropdownSelection:
    def _make_sim_combat(self, clock):
        from tests.sim import SimDevice

        state = {'mult': 1, 'expanded': False}

        class ChestDropdownSim(SimDevice):
            def on_click(self, button):
                if button.name == CHEST_MULTI_BUTTON.name:
                    state['expanded'] = True
                elif button.name == 'OCR_消耗 3 倍领取':
                    state['mult'] = 3
                    state['expanded'] = False
                elif button.name == 'OCR_消耗 2 倍领取':
                    state['mult'] = 2
                    state['expanded'] = False

        dev = ChestDropdownSim(clock=clock)
        c = Combat(config=Config('template', task='Dungeon'), device=dev)
        return c, state

    def test_dropdown_selects_3x_via_ocr(self, clock, monkeypatch):
        c, state = self._make_sim_combat(clock)

        # Simulate header OCR temporarily occluded (None) while dropdown is expanded
        monkeypatch.setattr(
            Combat,
            'chest_get_multiplier',
            lambda self: None if state['expanded'] else state['mult'],
        )

        def fake_detect(self, image, direct_ocr=False):
            assert self.area == CHEST_MULTI_OPTIONS_AREA
            if not state['expanded']:
                return []
            return [
                BoxedResult((800, 275, 960, 310), '消耗 1 倍领取', 0.99),
                BoxedResult((800, 320, 960, 355), '消耗 2 倍领取', 0.99),
                BoxedResult((800, 365, 960, 400), '消耗 3 倍领取', 0.99),
            ]

        monkeypatch.setattr('tasks.combat.stamina.Ocr.detect_and_ocr', fake_detect)

        actual = c.chest_set_multiplier(3)
        assert actual == 3
        assert state['mult'] == 3
        assert [b.name for b in c.device.clicks] == ['CHEST_MULTI_DROPDOWN', 'OCR_消耗 3 倍领取']

    def test_dropdown_timeout_falls_back_to_actual_multiplier(self, clock, monkeypatch):
        c, state = self._make_sim_combat(clock)
        monkeypatch.setattr(Combat, 'chest_get_multiplier', lambda self: state['mult'])
        # Option 3x never appears in dropdown
        monkeypatch.setattr('tasks.combat.stamina.Ocr.detect_and_ocr', lambda self, image, direct_ocr=False: [
            BoxedResult((800, 275, 960, 310), '消耗 1 倍领取', 0.99),
        ])

        actual = c.chest_set_multiplier(3)
        assert actual == 1
        assert CHEST_MULTI_AREA == (796, 232, 968, 268)


class TestChestAccountingAndSafety:
    def _make_combat(self, cost=30, limit=0, reserve=0, max_mult=3):
        c = Combat(config=Config('template', task='Dungeon'),
                   device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        c.combat_cost = cost
        c.combat_limit = limit
        c.combat_reserve = reserve
        c.combat_claim = True
        c.combat_chest_multiplier = max_mult
        c.combat_done = 0
        c.combat_claimed = 0
        c.combat_resource = None
        return c

    def test_multi_claim_5_runs_in_2_fights(self, monkeypatch):
        c = self._make_combat(cost=30, limit=5, max_mult=3)
        stamina = [251]
        selected = []

        monkeypatch.setattr(Combat, 'combat_resource_get_chest', lambda self: stamina[0])
        monkeypatch.setattr(Combat, 'chest_read_price', lambda self, known=0: known)
        monkeypatch.setattr(Combat, 'chest_get_multiplier', lambda self: 1)

        def fake_set(self, target, skip_first_screenshot=True):
            selected.append(target)
            return target

        monkeypatch.setattr(Combat, 'chest_set_multiplier', fake_set)

        # Fight 1: claims 3x (90 stamina)
        assert c._combat_chest_decide() is True
        assert selected == [3]
        assert (c.combat_done, c.combat_claimed, c.combat_resource) == (3, 3, 161)
        assert c._combat_can_again() is True

        # Fight 2: only 2 runs left under limit=5 -> claims 2x (60 stamina)
        stamina[0] = 161
        assert c._combat_chest_decide() is True
        assert selected == [3, 2]
        assert (c.combat_done, c.combat_claimed, c.combat_resource) == (5, 5, 101)
        assert c._combat_can_again() is False

    def test_fallback_multiplier_keeps_accounting_accurate(self, monkeypatch):
        c = self._make_combat(cost=30, limit=5, max_mult=3)
        monkeypatch.setattr(Combat, 'combat_resource_get_chest', lambda self: 200)
        monkeypatch.setattr(Combat, 'chest_read_price', lambda self, known=0: known)
        monkeypatch.setattr(Combat, 'chest_get_multiplier', lambda self: 1)
        # Dropdown failed to change from 1x
        monkeypatch.setattr(Combat, 'chest_set_multiplier', lambda self, target, skip_first_screenshot=True: 1)

        assert c._combat_chest_decide() is True
        assert (c.combat_done, c.combat_claimed, c.combat_resource) == (1, 1, 170)

    def test_stuck_high_multiplier_unaffordable_declines_safely(self, monkeypatch):
        c = self._make_combat(cost=30, limit=5, max_mult=3)
        monkeypatch.setattr(Combat, 'combat_resource_get_chest', lambda self: 50)
        monkeypatch.setattr(Combat, 'chest_read_price', lambda self, known=0: 90)
        monkeypatch.setattr(Combat, 'chest_get_multiplier', lambda self: 3)
        # Unable to switch back to 1x, remains at 3x (costs 90 > 50)
        monkeypatch.setattr(Combat, 'chest_set_multiplier', lambda self, target, skip_first_screenshot=True: 3)

        assert c._combat_chest_decide() is False
        assert c.combat_claimed == 0
        assert c.combat_done == 1
        assert c.combat_resource == 50

    def test_default_multiplier_leaves_1x_alone(self, monkeypatch):
        c = self._make_combat(cost=30, limit=2, max_mult=1)
        monkeypatch.setattr(Combat, 'combat_resource_get_chest', lambda self: 120)
        monkeypatch.setattr(Combat, 'chest_read_price', lambda self, known=0: known)
        monkeypatch.setattr(Combat, 'chest_get_multiplier', lambda self: 1)
        monkeypatch.setattr(Combat, 'chest_set_multiplier', lambda self, t: pytest.fail('must not set dropdown at 1x'))

        assert c._combat_chest_decide() is True
        assert (c.combat_done, c.combat_claimed, c.combat_resource) == (1, 1, 90)

    def _popup(self, monkeypatch, cost, shown, resource, settable=True):
        """The chest popup: its price is that of the selected multiplier"""
        state = {'shown': shown, 'selected': [], 'frames': []}

        def select(self, target):
            state['selected'].append(target)
            if settable:
                state['shown'] = target
            return state['shown']
        monkeypatch.setattr(Combat, 'combat_resource_get_chest', lambda self: resource)
        monkeypatch.setattr(Combat, 'chest_read_price', lambda self, known=0: cost * (state['shown'] or 1))
        monkeypatch.setattr(Combat, 'chest_get_multiplier', lambda self: state['shown'])
        monkeypatch.setattr(Combat, 'chest_set_multiplier', select)
        monkeypatch.setattr('tasks.combat.combat.save_frame', lambda *args: state['frames'].append(args[1:]))
        return state

    @pytest.mark.parametrize('cost,shown,wanted,resource,claimed', [
        # 12-23 05:49, 危机讨伐 after a dungeon claimed three-fold: "2 < 3", a won chest was left
        (1, 3, 1, 2, 1),
        # 12-21 05:38: two keys were spent for one run
        (1, 2, 1, 10, 1),
        # 12-21 16:04: "36 < 60", four won chests in a row were left
        (30, 2, 1, 36, 1),
        (30, 2, 3, 36, 1),
        # Up as well
        (30, 1, 3, 251, 3),
        (30, 3, 3, 65, 2),
    ])
    def test_multiplier_of_the_last_claim(self, monkeypatch, cost, shown, wanted, resource, claimed):
        c = self._make_combat(cost=cost, limit=3, max_mult=wanted)
        state = self._popup(monkeypatch, cost, shown, resource)
        assert c._combat_chest_decide() is True
        assert state['selected'] == [claimed]
        assert (c.combat_done, c.combat_claimed, c.combat_resource) == (claimed, claimed, resource - cost * claimed)
        assert state['frames'] == []

    def test_multiplier_not_settable(self, monkeypatch):
        """Never for more than planned, and not the same fight again for the same answer"""
        c = self._make_combat(cost=1, limit=0, max_mult=1)
        state = self._popup(monkeypatch, 1, 3, 10, settable=False)
        assert c._combat_chest_decide() is False
        assert (c.combat_claimed, c.combat_resource) == (0, 10)
        assert state['frames'] == [('combat', 'chest_left')]
        assert not c._combat_can_again()

    @pytest.mark.parametrize('price', [None, 3])
    def test_multiplier_not_read(self, monkeypatch, clock, price):
        c = self._make_combat(cost=1, limit=1, max_mult=1)
        c.device.screenshot = lambda: clock.tick(0.3)
        state = self._popup(monkeypatch, 1, None, 10)
        monkeypatch.setattr(Combat, 'chest_read_price', lambda self, known=0: price)
        assert c._combat_chest_decide() is False
        assert c.combat_claimed == 0
        assert state['frames'] == [('combat', 'chest_left')]

    def test_popup_still_opening(self, monkeypatch, clock):
        c = self._make_combat(cost=1, limit=1, max_mult=1)
        c.device.screenshot = lambda: clock.tick(0.3)
        state = self._popup(monkeypatch, 1, 3, 2)
        looks = [None, None]
        monkeypatch.setattr(Combat, 'chest_get_multiplier', lambda self: looks.pop() if looks else state['shown'])
        assert c._combat_chest_decide() is True
        assert (c.combat_claimed, c.combat_resource) == (1, 1)

    def test_leftover_chest(self, monkeypatch, clock):
        """Nothing is known about the chest: the price of one claim is told by the selector"""
        c = self._make_combat()
        self._popup(monkeypatch, 30, 3, 100)
        assert c.chest_single_cost() == 30

    @image('combat/chest.webp')
    def test_look(self, main: Combat):
        assert main.chest_look(30, select=True) == (1, 30)
        assert main.chest_single_cost() == 30

    def test_weekly_chest_without_selector_claims_1x(self, monkeypatch, clock):
        c = self._make_combat(cost=40, limit=3, max_mult=3)
        c.device.screenshot = lambda: clock.tick(0.3)
        monkeypatch.setattr(Combat, 'combat_resource_get_chest', lambda self: 120)
        monkeypatch.setattr(Combat, 'chest_read_price', lambda self, known=0: 40)
        monkeypatch.setattr(Combat, 'chest_get_multiplier', lambda self: None)
        monkeypatch.setattr(Combat, 'chest_set_multiplier', lambda self, t: pytest.fail('must not click when None'))

        assert c._combat_chest_decide() is True
        assert (c.combat_done, c.combat_claimed, c.combat_resource) == (1, 1, 80)

    def test_dungeon_weekly_and_main_quest_force_1x_while_normal_uses_max(self, monkeypatch):
        # Critical weekly BP safety: BattlePassTask_1001203/1001204 (condition 15010) stays 1x
        d = Dungeon(config=Config('template', task='Dungeon'),
                    device=ScreenshotDevice(np.zeros((720, 1280, 3), dtype=np.uint8)))
        for grp in (d.config.DungeonWeekWeapon, d.config.DungeonWeekMaterial, d.config.DungeonRunsToday,
                    d.config.DungeonLossesToday, d.config.PotionUsedToday, d.config.DungeonWeeklyLosses,
                    d.config.MainQuestWeek):
            monkeypatch.setattr(type(grp), 'update', lambda self: None)

        seen_mults = []

        def fake_combat(self, cost, limit=0, reserve=0, claim=True):
            seen_mults.append(self.combat_chest_multiplier)
            self.combat_claimed = limit or 1
            self.combat_done = limit or 1
            self.combat_defeated = False
            return self.combat_done

        monkeypatch.setattr(Dungeon, 'combat', fake_combat)
        monkeypatch.setattr(Dungeon, 'potion_run', lambda self, need: 0)
        monkeypatch.setattr(Dungeon, 'dungeon_prepare', lambda self, stage, reserve: (stage, 1, 30))
        monkeypatch.setattr(Dungeon, 'dungeon_potion_left', lambda self: False)
        monkeypatch.setattr(Dungeon, 'ui_ensure', lambda self, page, skip_first_screenshot=True: None)
        monkeypatch.setattr(Dungeon, 'team_active_set', lambda self, slot, skip_first_screenshot=True: None)
        monkeypatch.setattr(Dungeon, 'stamina_get', lambda self, chest=False, skip_first_screenshot=True: 200)
        monkeypatch.setattr(Dungeon, 'main_quest_stage_set', lambda self, code, skip_first_screenshot=True: True)
        monkeypatch.setattr(Dungeon, 'main_quest_leave', lambda self, skip_first_screenshot=True: True)

        # Weekly run -> 1x
        d.dungeon_weekly_run(DailyDungeon.find('DailyDungeon_301'), need=2, reserve=0)
        # Main quest run -> 1x
        d.dungeon_main_quest_run(need=2, reserve=0)
        # Normal dungeon_run -> max multiplier (3x), restored to 1 afterward
        d.dungeon_run(DailyDungeon.find('DailyDungeon_101'), reserve=0, limit=3)

        assert seen_mults == [1, 1, 3]
        assert d.combat_chest_multiplier == 1
