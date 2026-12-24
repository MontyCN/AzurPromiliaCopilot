from types import SimpleNamespace

import numpy as np
import pytest
from alasio.testing.screenshot import image

from assets.combat.finish.asset import (
    CHEST_CHECK,
    CHEST_CLAIM,
    CHEST_DECLINE,
    CRISIS_RESULT_BACK,
    CRISIS_STATISTICS,
    DEFEAT_CHECK,
    DEFEAT_EXIT,
    DEFEAT_REVIVE,
    RESULT_AGAIN,
    RESULT_BACK,
)
from assets.combat.prepare.asset import COMBAT_SOLO, CRISIS_SOLO, SETUP_CHECK, SETUP_START
from assets.combat.state.asset import AUTO_COLLECT_CHECK, COMBAT_APPROACH
from tasks.base.page import page_commission, page_dungeon_daily, page_main, page_weekly_remnant
from tasks.combat.combat import Combat
from tasks.combat.difficulty import DifficultyBar
from tasks.combat.state import CombatState, hp_bar_ratio

DAILY_BAR = DifficultyBar('Daily', first=(893, 235))
WEEKLY_BAR = DifficultyBar('Weekly', first=(891, 268))
SETUP_BAR = DifficultyBar('Setup', first=(176, 195), pitch=55)


def dimmed(image):
    """
    The frame with the HP bar a little darker or less red, as the bar looks on other frames
    """
    for red in (5, 10, 15, 20):
        frame = image.astype(int)
        frame[640:670, 490:790, 0] -= red
        yield np.clip(frame, 0, 255).astype(np.uint8)
    for scale in (0.95, 0.9):
        frame = image.astype(float)
        frame[640:670, 490:790] *= scale
        yield np.clip(frame, 0, 255).astype(np.uint8)


def cut_bar(image, ratio):
    """
    The frame of abyss_v_wave2.webp (2525/4835) with the fill ending at ratio, the lost part copied from an empty
    column
    """
    image = image.copy()
    cut = int(round(ratio * 278))
    image[651:658, 501 + cut:501 + 112] = image[651:658, 501 + 210:501 + 211]
    return image


def only_page(main, page):
    """
    The page is recognized, and no other page is
    """
    from tasks.base.page import Page
    matched = [p for p in Page.iter_pages() if main.ui_page_appear(p)]
    assert matched == [page], matched


class TestPages:
    @image('combat/hub.webp')
    def test_hub(self, main: Combat):
        only_page(main, page_commission)
        assert main.ui_get_current_page() == page_commission

    @image('dungeon/catalog.webp')
    def test_daily_catalog(self, main: Combat):
        only_page(main, page_dungeon_daily)
        assert main.is_combat_ready()
        assert main.appear(COMBAT_SOLO)
        assert not main.appear(CRISIS_SOLO)

    @image('weekly/catalog.webp')
    def test_weekly_catalog(self, main: Combat):
        only_page(main, page_weekly_remnant)
        assert main.appear(COMBAT_SOLO)
        from module.base.button import get_button
        assert get_button(COMBAT_SOLO).area[1] > 600

    @image('crisis/catalog.webp')
    def test_crisis_catalog(self, main: Combat):
        assert main.is_combat_ready()
        assert main.appear(CRISIS_SOLO)
        assert not main.appear(COMBAT_SOLO)

    @image('combat/setup.webp')
    def test_setup(self, main: Combat):
        assert main.appear(SETUP_CHECK)
        assert main.appear(SETUP_START)
        assert not main.is_combat_ready()
        for page in (page_main, page_commission, page_dungeon_daily, page_weekly_remnant):
            assert not main.ui_page_appear(page)


class TestHud:
    @image('combat/hud_auto_off.webp')
    def test_auto_off(self, main: Combat):
        assert main.is_combat_executing()
        assert not main.is_combat_auto_on()
        assert main.appear(COMBAT_APPROACH)
        assert not main.ui_page_appear(page_main)
        # Acts only when the toggle stays off
        assert not main.handle_combat_auto()
        from alasio.base.timer import Timer
        main._auto_off_timer = Timer(0).start()
        assert main.handle_combat_auto()

    @image('combat/hud_auto_on.webp')
    def test_auto_on(self, main: Combat):
        assert main.is_combat_executing()
        assert main.is_combat_auto_on()
        assert not main.appear(COMBAT_APPROACH)
        assert not main.handle_combat_auto()

    @image('combat/cutscene.webp')
    def test_cutscene(self, main: Combat):
        assert main.is_combat_cutscene()
        assert not main.is_combat_executing()

    @image('combat/auto_collect.webp')
    def test_auto_collect(self, main: Combat):
        assert main.appear(AUTO_COLLECT_CHECK)
        assert main.handle_auto_collect_popup()

    @image('weekly/settlement.webp')
    def test_settlement(self, main: Combat):
        # After a claim the HUD shows again with a countdown, it is still the HUD
        assert main.is_combat_executing()
        assert not main.appear(CHEST_CHECK)


class TestFinish:
    @image('combat/chest.webp')
    def test_chest(self, main: Combat):
        assert main.appear(CHEST_CHECK)
        assert main.appear(CHEST_CLAIM)
        assert main.appear(CHEST_DECLINE)
        assert not main.is_combat_executing()
        assert main.stamina_read_chest() == 251
        assert main.chest_get_cost(default=0) == 30

    @image('combat/chest_dark.webp')
    def test_chest_dark(self, main: Combat):
        assert main.appear(CHEST_CHECK)
        assert main.stamina_read_chest() == 133
        assert main.chest_get_cost(default=0) == 30

    @image('weekly/chest.webp')
    def test_chest_weekly(self, main: Combat):
        assert main.appear(CHEST_CHECK)
        assert main.stamina_read_chest() == 36
        assert main.chest_get_cost(default=0) == 40

    @image('combat/result.webp')
    def test_result(self, main: Combat):
        assert main.appear(RESULT_AGAIN)
        assert main.appear(RESULT_BACK)
        assert not main.appear(CHEST_CHECK)
        assert not main.is_combat_ready()

    @image('combat/result_event.webp')
    def test_result_event(self, main: Combat):
        # An event stage cleared before, 12-22: the two buttons further right, a run waited here until it was stuck
        assert main.appear(RESULT_AGAIN)
        assert main.appear(RESULT_BACK)

    @image('combat/result_weekly.webp')
    def test_result_weekly(self, main: Combat):
        assert main.appear(RESULT_AGAIN)
        assert main.appear(RESULT_BACK)

    @image('combat/defeat.webp')
    def test_defeat(self, main: Combat):
        assert main.appear(DEFEAT_CHECK)
        assert main.appear(DEFEAT_EXIT)
        assert not main.appear(DEFEAT_REVIVE)
        assert not main.appear(CHEST_CHECK)
        assert not main.handle_world_revive()

    @image('combat/defeat_revive.webp')
    def test_defeat_revive(self, main: Combat):
        from tasks.map.world.world import World

        assert main.appear(DEFEAT_CHECK)
        assert main.appear(DEFEAT_REVIVE)
        assert not main.appear(DEFEAT_EXIT)
        assert not main.appear(CHEST_CHECK)
        assert World.is_world_dead(main)
        assert main.ui_additional()
        assert [button.name for button in main.device.clicks] == ['DEFEAT_REVIVE']

    @image('crisis/mvp.webp')
    def test_crisis_mvp(self, main: Combat):
        assert main.appear(CRISIS_STATISTICS)
        assert not main.appear(CRISIS_RESULT_BACK)

    @image('crisis/result.webp')
    def test_crisis_result(self, main: Combat):
        assert main.appear(CRISIS_STATISTICS)
        assert main.appear(CRISIS_RESULT_BACK)


class TestResource:
    @image('dungeon/catalog.webp')
    def test_stamina_250(self, main: Combat):
        assert main.stamina_read_top() == 250

    @image('dungeon/catalog_low.webp')
    def test_stamina_22(self, main: Combat):
        assert main.stamina_read_top() == 22

    @image('weekly/catalog.webp')
    def test_stamina_weekly(self, main: Combat):
        assert main.stamina_read_top() == 35

    @image('combat/setup.webp')
    def test_stamina_setup(self, main: Combat):
        assert main.stamina_read_top() == 250


class TestDifficulty:
    @image('dungeon/catalog.webp')
    def test_daily(self, main: Combat):
        from tasks.combat.difficulty import CombatDifficulty
        assert CombatDifficulty.difficulty_selected(main, DAILY_BAR) == 1
        assert CombatDifficulty.difficulty_unlocked(main, DAILY_BAR) == 2

    @image('weekly/catalog.webp')
    def test_weekly(self, main: Combat):
        from tasks.combat.difficulty import CombatDifficulty
        assert CombatDifficulty.difficulty_selected(main, WEEKLY_BAR) == 0
        assert CombatDifficulty.difficulty_unlocked(main, WEEKLY_BAR) == 2

    @image('combat/setup.webp')
    def test_setup(self, main: Combat):
        from tasks.combat.difficulty import CombatDifficulty
        assert CombatDifficulty.difficulty_selected(main, SETUP_BAR) == 1
        assert CombatDifficulty.difficulty_unlocked(main, SETUP_BAR) == 2


class TestHubStar:
    @image('combat/hub_star.webp')
    def test_hub_star(self, main: Combat):
        from tasks.base.page import page_commission_star
        only_page(main, page_commission_star)


class TestCombatStandby:
    @image('combat/hud_standby.webp')
    def test_standby_is_waiting(self, main: CombatState):
        # Wave 1 of 2 done, the next wave is out of reach, native auto stands by
        assert main.is_combat_executing()
        assert main.is_combat_auto_on()
        assert main.is_combat_waiting()

    @image('combat/hud_auto_on.webp')
    def test_fighting_is_not_waiting(self, main: CombatState):
        assert main.is_combat_executing()
        assert not main.is_combat_waiting()


class TestProgress:
    @image('combat/stall_28404.webp')
    def test_damage(self, main: CombatState):
        # Wave 2 of 银光闪闪 II, the counter where the lost fights of 2026-12-02 froze
        assert main.is_combat_executing()
        assert main.combat_damage() == 28404

    @image('combat/stall_golem.webp')
    def test_damage_golem(self, main: CombatState):
        # Difficulty I, the elite 火岩卫 in front, auto battle on
        assert main.is_combat_executing()
        assert main.is_combat_auto_on()
        assert main.combat_damage() == 8219

    @image('combat/stall_28404.webp')
    def test_stall_clock(self, main: CombatState, monkeypatch):
        import tasks.combat.state as state
        now = [1000.]
        monkeypatch.setattr(state.time, 'time', lambda: now[0])
        main.combat_progress_reset()
        now[0] = 1001.
        # A single read does not count, particles may add a digit
        assert main.combat_progress_update() == 1.
        assert main._progress_damage == 0
        # The damage is read every 3 s only
        now[0] = 1002.
        assert main.combat_progress_update() == 2.
        assert main._progress_damage == 0
        now[0] = 1004.
        assert main.combat_progress_update() == 0.
        assert main._progress_damage == 28404
        # No increase for 46 s
        now[0] = 1050.
        assert main.combat_progress_update() == 46.
        # The clock stops without the HUD (cutscene, cut-in, popup)
        now[0] = 1060.
        assert main.combat_progress_update(hud=False) == 46.
        now[0] = 1070.
        assert main.combat_progress_update() == 56.

    @image('combat/stall_28404.webp')
    def test_rising_damage(self, main: CombatState, monkeypatch):
        # The counterexample of the outside review (2026-12-03): 0, 300 ... 12300 read every 3 s for 123 s
        # is a fight that progresses, never a stall
        import tasks.combat.state as state
        now = [0.]
        reads = iter(range(0, 12301, 300))
        monkeypatch.setattr(state.time, 'time', lambda: now[0])
        monkeypatch.setattr(type(main), 'combat_damage', lambda self: next(reads))
        main.combat_progress_reset()
        stalled = []
        for t in range(0, 124, 3):
            now[0] = float(t)
            stalled.append(main.combat_progress_update())
        assert max(stalled) <= 6.
        assert main._progress_damage == 12000

    @image('combat/stall_28404.webp')
    def test_damage_spike(self, main: CombatState, monkeypatch):
        # A single read with a digit of skill particles added does not count, the next real one does
        import tasks.combat.state as state
        now = [0.]
        reads = iter([31537, 31537, 234425, 36115, 36115])
        monkeypatch.setattr(state.time, 'time', lambda: now[0])
        monkeypatch.setattr(type(main), 'combat_damage', lambda self: next(reads))
        main.combat_progress_reset()
        counted = []
        for t in range(0, 15, 3):
            now[0] = float(t)
            main.combat_progress_update()
            counted.append(main._progress_damage)
        assert counted == [0, 31537, 31537, 36115, 36115]

    @image('combat/leave_confirm.webp')
    def test_leave_confirm(self, main: Combat):
        # The door of the HUD asks 确定退出副本?, the usual 提示 dialog
        from assets.base.popup.asset import POPUP_CONFIRM
        assert main.appear(POPUP_CONFIRM)
        assert not main.is_combat_executing()
        assert main.handle_popup_confirm()


class TestHudState:
    @image('combat/stall_28404.webp')
    def test_standby(self, main: CombatState):
        assert main.is_auto_standby()
        assert not main.is_auto_fighting()
        assert not main.is_player_takeover()
        # 2638/3608
        assert main.is_hp_bar()
        assert abs(main.hp_ratio() - 0.731) < 0.01

    @image('combat/stall_golem.webp')
    def test_fighting(self, main: CombatState):
        assert main.is_auto_fighting()
        assert not main.is_auto_standby()
        assert main.hp_ratio() == 1.

    @image('combat/takeover.webp')
    def test_takeover(self, main: CombatState):
        # The joystick was held, auto battle hands the control over for a moment
        assert main.is_player_takeover()
        assert not main.is_auto_fighting()
        assert not main.is_auto_standby()
        assert abs(main.hp_ratio() - 0.731) < 0.01

    @image('combat/team_s1_start.webp')
    def test_world_standby(self, main: CombatState):
        # The world HUD shows the same banner while native auto battle is on
        assert main.is_auto_standby()
        assert not main.is_combat_executing()
        # The slot badge covers the end of a full bar
        assert main.hp_ratio() == 1.

    @image('combat/team_s1_switch1.webp')
    def test_world_no_banner(self, main: CombatState):
        assert not main.is_auto_standby()
        assert not main.is_auto_fighting()
        assert not main.is_player_takeover()
        assert main.hp_ratio() == 1.

    @image('combat/field_combo.webp')
    def test_field_hp(self, main: CombatState):
        # A field fight, the fill a bit dimmer than on the dungeon HUD
        assert main.is_hp_bar()
        assert main.hp_ratio() == 1.

    @image('combat/hp_blue.webp')
    def test_blue_bar(self, main: CombatState):
        # 塑流圜影VII, the bar drawn light blue while a buff of the team is up: 2999/4116, the lost part lavender
        assert main.is_hp_bar()
        assert abs(main.hp_ratio() - 0.729) < 0.01

    @image('combat/skill_moyin_one.webp')
    def test_blue_bar_full(self, main: CombatState):
        assert main.is_hp_bar()
        assert main.hp_ratio() == 1.

    @image('combat/abyss_v_wave2.webp')
    def test_hp_ratio_reads_through_wide_centered_hp_digits_and_low_hp(self, main: CombatState):
        # 2525/4835 = 52.2%: wide digits ("4835") sit over cols 110..170 and must not freeze hp_ratio at 0.59!
        assert main.is_hp_bar()
        assert abs(main.hp_ratio() - (2525 / 4835)) < 0.02
        base = main.device.image.copy()
        empty_col = base[651:658, 501 + 210:501 + 211].copy()
        for target_hp in (0.12, 0.24, 0.35):
            sim = base.copy()
            cut = int(round(target_hp * 278))
            sim[651:658, 501 + cut:501 + 112] = empty_col
            assert abs(hp_bar_ratio(sim) - target_hp) < 0.015

    @image('combat/hp_blue_full.webp')
    def test_blue_bar_dim_full(self, main: CombatState):
        # 12-15 ParticleFarm: the fill of the blue look has a red channel of 135-175, 5-15 lower on some frames and
        # the old reader saw the whole bar lost, 2% at full HP at every switch, then a retreat 1 s into a fight
        assert main.is_hp_bar()
        assert main.hp_ratio() == 1.
        for frame in dimmed(main.device.image):
            assert hp_bar_ratio(frame) == 1.

    @image('combat/hp_blue_end_glow.webp')
    def test_blue_bar_end_glow(self, main: CombatState):
        # 5044/5044: the rounded end of the fill glows over the frame lines of the bar, still full
        assert main.is_hp_bar()
        assert main.hp_ratio() == 1.
        for frame in dimmed(main.device.image):
            assert hp_bar_ratio(frame) == 1.

    @image('combat/hud_moyin.webp')
    def test_blue_bar_dim_moyin(self, main: CombatState):
        for frame in dimmed(main.device.image):
            assert hp_bar_ratio(frame) == 1.

    @image('combat/hp_blue.webp')
    def test_blue_bar_dim_lost(self, main: CombatState):
        # 2999/4116, the lost part lavender
        for frame in dimmed(main.device.image):
            assert abs(hp_bar_ratio(frame) - 0.729) < 0.01

    @image('combat/hp_blue_scene.webp')
    def test_blue_bar_blue_scene(self, main: CombatState):
        # 5923/7136: the lost part shows a bright blue scene, as light as the fill, the old reader saw it full
        assert main.is_hp_bar()
        assert abs(main.hp_ratio() - 5923 / 7136) < 0.01
        for frame in dimmed(main.device.image):
            assert abs(hp_bar_ratio(frame) - 5923 / 7136) < 0.01

    @image('combat/hp_blue_text_end.webp')
    def test_blue_bar_end_at_text(self, main: CombatState):
        # 4568/7260, the fill ends at the HP text over a blue scene
        assert main.is_hp_bar()
        assert abs(main.hp_ratio() - 4568 / 7260) < 0.01
        for frame in dimmed(main.device.image):
            assert abs(hp_bar_ratio(frame) - 4568 / 7260) < 0.05

    @image('combat/abyss_v_wave2.webp')
    def test_low_hp_lasts(self, main: CombatState, monkeypatch):
        # A low reading acts (switch, retreat): it is returned once HP_CONFIRM_SECONDS have no higher one
        from tasks.combat import state
        now = [100.]
        monkeypatch.setattr(state, 'time', SimpleNamespace(time=lambda: now[0]))
        base = main.device.image
        assert abs(main.hp_ratio() - 0.522) < 0.02
        main.device.image = cut_bar(base, 0.15)
        assert abs(main.hp_ratio() - 0.522) < 0.02
        # The same frame read again is no second frame
        assert abs(main.hp_ratio() - 0.522) < 0.02
        # A quick look later it may be the same effect over the bar
        now[0] += 0.3
        main.device.image = cut_bar(base, 0.13)
        assert abs(main.hp_ratio() - 0.522) < 0.02
        now[0] += 0.5
        main.device.image = cut_bar(base, 0.12)
        assert abs(main.hp_ratio() - 0.15) < 0.015
        # Back up: at once
        main.device.image = base.copy()
        assert abs(main.hp_ratio() - 0.522) < 0.02
        # A single low frame between two fine ones never shows
        main.device.image = cut_bar(base, 0.05)
        assert abs(main.hp_ratio() - 0.522) < 0.02
        main.device.image = base.copy()
        assert abs(main.hp_ratio() - 0.522) < 0.02

    @pytest.mark.parametrize('hit, every', [(.12, .5), (.15, .6)])
    @pytest.mark.parametrize('look', [.3, .7])
    def test_steady_damage_is_seen_before_she_falls(self, monkeypatch, hit, every, look):
        # Hits faster than HP_CONFIRM_SECONDS: each one is a new reading, none is ever read twice
        from tasks.combat import state
        now = [0.]
        monkeypatch.setattr(state, 'time', SimpleNamespace(time=lambda: 100. + now[0]))
        monkeypatch.setattr(state, 'hp_bar_ratio', lambda image: image[0])
        main = CombatState.__new__(CombatState)
        real, seen = {}, {}
        while now[0] < 6.:
            raw = max(.9 - hit * int(now[0] / every + 1e-6), 0.)
            main.device = SimpleNamespace(image=[raw])
            hp = main.hp_ratio()
            for limit in (.45, .2):
                if raw < limit:
                    real.setdefault(limit, now[0])
                if hp < limit:
                    seen.setdefault(limit, now[0])
            now[0] += look
        for limit in (.45, .2):
            assert seen[limit] - real[limit] <= state.HP_CONFIRM_SECONDS + look + .01

    @image('combat/defeat.webp')
    def test_no_bar_defeat(self, main: CombatState):
        # DUEL DEFEAT: bright art where the bar would be, no dark edges around it
        assert not main.is_hp_bar()

    @image('combat/enemy_cutin.webp')
    def test_no_bar_cutin(self, main: CombatState):
        # A skill cut-in hides the HUD: no reading, not an empty bar
        assert not main.is_hp_bar()

    @image('combat/cutscene.webp')
    def test_no_bar_cutscene(self, main: CombatState):
        assert not main.is_hp_bar()


class TestStaminaOcr:
    def test_slash_read_as_one(self):
        from tasks.combat.stamina import StaminaCounter
        ocr = StaminaCounter((0, 0, 10, 10))
        # Chest popup of 结晶萃取 II, 2026-12-02: 99/300 read as '991300'
        assert ocr.format_result(ocr.after_process('991300')) == (99, 201, 300)
        assert ocr.format_result(ocr.after_process('99/300')) == (99, 201, 300)
        assert ocr.format_result(ocr.after_process('1001300')) == (100, 200, 300)
        # A dropped slash is ambiguous, left unreadable
        assert ocr.format_result(ocr.after_process('99300')) == (0, 0, 0)


class TestCutscene:
    @image('combat/cutscene.webp')
    def test_boss_intro_skipped(self, main: Combat):
        # The boss entrance cutscene of a commission is a story scene: SKIP next to AUTO
        assert main.is_combat_cutscene()
        assert main.handle_story_skip()
        assert str(main.device.clicks[-1]) == 'STORY_SKIP'


class TestWeaponHud:
    @image('combat/weapon_approach.webp')
    def test_approach(self, main: Combat):
        # 苍雷之卫 I: 前往调查 0/1 with the target 15 m ahead, native auto battle 待机中, and no auto toggle
        # on this HUD: the walk must start without it
        from assets.combat.state.asset import COMBAT_APPROACH, COMBAT_AUTO_ON
        assert main.appear(COMBAT_APPROACH)
        assert main.is_auto_standby()
        assert not main.appear(COMBAT_AUTO_ON)
        assert main.is_combat_executing()


class TestLeftOverPages:
    """What a commission leaves on screen when a session stops after its fight: known pages, left for free"""

    @image('combat/chest.webp')
    def test_chest(self, main: Combat):
        from alasio.testing.screenshot_device import ScreenshotNotProvided
        from tasks.base.page import page_combat_chest
        assert main.ui_get_current_page() == page_combat_chest
        with pytest.raises(ScreenshotNotProvided):
            main.ui_ensure(page_main)
        # 不领取结算, never 领取结算
        assert main.device.clicks[-1].name == 'CHEST_DECLINE'

    @image('combat/result.webp')
    def test_result(self, main: Combat):
        from alasio.testing.screenshot_device import ScreenshotNotProvided
        from tasks.base.page import page_combat_result
        assert main.ui_get_current_page() == page_combat_result
        with pytest.raises(ScreenshotNotProvided):
            main.ui_ensure(page_main)
        assert main.device.clicks[-1].name == 'RESULT_BACK'

    @image('dungeon/main_quest_result.webp')
    def test_main_quest_result(self, main: Combat):
        from alasio.testing.screenshot_device import ScreenshotNotProvided
        from tasks.base.page import page_main_quest_result
        assert main.ui_get_current_page() == page_main_quest_result
        with pytest.raises(ScreenshotNotProvided):
            main.ui_ensure(page_main)
        assert main.device.clicks[-1].name == 'MAIN_RESULT_BACK'


class TestManualFight:
    """A stage never cleared has no auto battle (live 12-04 01:15-01:20, 银光闪闪 II against III)"""

    @image('combat/auto_cleared.webp')
    def test_cleared_has_auto(self, main: Combat):
        # 银光闪闪 II, won before: the toggle top right, on, 自动战斗中
        from assets.combat.state.asset import COMBAT_AUTO_ON
        assert main.is_combat_executing()
        assert main.appear(COMBAT_AUTO_ON)
        assert main.is_auto_fighting()

    @image('combat/manual_approach.webp')
    def test_uncleared_approach(self, main: Combat):
        # 银光闪闪 III, never won: no toggle, no banner; 前往调查 is walked to by hand
        from assets.combat.state.asset import COMBAT_APPROACH, COMBAT_AUTO_OFF, COMBAT_AUTO_ON
        assert main.is_combat_executing()
        assert not main.appear(COMBAT_AUTO_ON) and not main.appear(COMBAT_AUTO_OFF)
        assert not main.is_auto_standby() and not main.is_auto_fighting()
        assert main.appear(COMBAT_APPROACH)
        inputs = manual_inputs(main)
        # Its marker, "15m" a little to the right of the middle, is run at
        from tests.combat.test_combat_manual import Stick
        main.__dict__['joystick'] = Stick()
        main.combat_manual_reset()
        main.combat_manual_step()
        assert main.joystick.moves == [('steer', 2, True)]
        assert not inputs.held and not inputs.taps

    @image('combat/manual_wave.webp')
    def test_uncleared_wave(self, main: Combat):
        # The wave of Lv.45 wolves came, nobody attacks without auto battle: one input a look, the lock on among them,
        # then attacks
        from tasks.combat.enemy import enemy_bars
        assert enemy_bars(main.device.image)
        inputs = manual_inputs(main)
        main.combat_manual_reset()
        for _ in range(5):
            main.combat_manual_step()
        assert 'FIGHT_LOCKON' in inputs.taps
        assert 'FIGHT_ATTACK' in inputs.taps

    @image('combat/manual_weapon_combo.webp')
    def test_weapon_flash(self, main: Combat):
        # 苍雷之卫 I: a big bird close by, its bar cut at the top of the screen, the COMBO counter washed out by
        # a skill flash: no bar, no COMBO, but damage a moment ago says it is a fight, not a walk
        import time
        from tasks.combat.enemy import enemy_bars
        assert not enemy_bars(main.device.image)
        assert not main.is_combo()
        inputs = manual_inputs(main)
        main.combat_progress_reset()
        main.combat_manual_reset()
        main._manual_seek = type('Due', (), {'reached': lambda self: True, 'reset': lambda self: None})()
        main._progress_time = time.time() - 2
        main.combat_manual_step()
        assert inputs.taps and not inputs.held
        # Nothing hit for a while and nothing in sight: a turn of the spiral looks for the wave
        main._progress_time = time.time() - 60
        main.combat_manual_step()
        assert inputs.held

    @image('combat/manual_weapon_elite.webp')
    def test_weapon_elite(self, main: Combat):
        # The ELITE Lv.41 at the top and a bird: bars to lock on to
        from tasks.combat.enemy import enemy_bars
        bars = enemy_bars(main.device.image)
        assert any(bar.y < 60 for bar in bars)

    @image('combat/manual_cleared.webp')
    def test_cleared_by_hand(self, main: Combat):
        # 烈炎之佑 II won by hand (live 12-04 09:03): 打开宝箱，领取任务奖励, the three goals ticked. The stage
        # is cleared, the next run has auto battle
        from assets.combat.state.asset import COMBAT_APPROACH, COMBAT_CHEST_GOAL
        assert main.is_combat_executing()
        assert main.appear(COMBAT_CHEST_GOAL)
        assert not main.appear(COMBAT_APPROACH)

    @image('combat/manual_approach.webp')
    def test_not_cleared_yet(self, main: Combat):
        from assets.combat.state.asset import COMBAT_CHEST_GOAL
        assert not main.appear(COMBAT_CHEST_GOAL)


class ManualInputs:
    """Inputs of the fight by hand, recorded instead of sent"""

    def __init__(self):
        self.taps = []
        self.held = []


def manual_inputs(main):
    from tasks.combat.field import FIGHT_ATTACK
    inputs = ManualInputs()

    def tap(button):
        inputs.taps.append('FIGHT_ATTACK' if button == FIGHT_ATTACK else str(button))

    main.control_tap = tap
    main.control_hold = lambda: inputs.held.append('hold')
    main.control_release = lambda: None
    main.joystick_hold = lambda dx, dy, duration=2.0: inputs.held.append((dx, dy))
    main.field_switch = lambda hp: False
    main._control_grab = lambda: None
    main.device.stuck_record_clear = lambda: None
    return inputs
