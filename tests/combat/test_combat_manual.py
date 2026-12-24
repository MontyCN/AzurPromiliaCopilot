"""The end of a fight won by hand: the goal 打开宝箱 is a win, the walk to its chest, and what the caller is told"""
import cv2
import numpy as np
import pytest
from alasio.base.timer import Timer
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from assets.combat.finish.asset import CRISIS_STATISTICS
from module.config.config import Config
from tasks.chest.indicator import ChestIndicator
from tasks.combat import chest_goal
from tasks.combat.combat import Combat


def frame(name):
    data = cv2.imread(f'collection/{name}.webp')
    assert data is not None, name
    return cv2.cvtColor(data, cv2.COLOR_BGR2RGB)


def frame_of(path):
    return cv2.cvtColor(cv2.imread(path), cv2.COLOR_BGR2RGB)


def with_row(name='combat/manual_cleared', source='chest/row'):
    """The cleared frame with the interaction row 宝箱 of the world HUD on it, the same icon and place"""
    out, row = frame(name).copy(), frame(source)
    out[348:381, 735:960] = row[348:381, 735:960]
    return out


def no_goal():
    """The cleared frame with its goal line painted over"""
    out = frame('combat/manual_cleared').copy()
    out[108:136, 20:260] = 90
    return out


class Film(ScreenshotDevice):
    """A device that shows one frame after the other, the last one stays"""

    def __init__(self, frames):
        super().__init__(frames[0])
        self.frames = list(frames)
        self.shown = 0

    def screenshot(self):
        self.shown += 1
        assert self.shown < 400, 'the loop does not end'
        self.set_image(self.frames[min(self.shown, len(self.frames) - 1)])
        return self.image

    def stuck_record_clear(self):
        pass

    def screenshot_interval_set(self, interval=None):
        pass


class Stick:
    camera = 0.

    def __init__(self):
        self.moves = []
        self.point = None

    def steer(self, bearing, run=False, radius=None):
        self.point = (1, 1)
        self.moves.append(('steer', round(bearing), run))

    def hold(self, bearing, seconds, run=False):
        self.moves.append(('hold', round(bearing), run))

    def camera_turn(self, degree):
        self.moves.append(('turn', round(degree)))

    def jump(self):
        self.moves.append(('jump',))

    def release(self):
        self.point = None
        self.moves.append(('release',))


def fighter(*frames, **attrs):
    main = Combat(config=Config('template', task='Dungeon'), device=Film(frames))
    main.__dict__['joystick'] = Stick()
    main.combat_chest_reset()
    main.combat_auto_exists = False
    main.swings = 0
    main._control_grab = lambda: None

    def swing():
        main.swings += 1
    main.combat_manual_step = swing
    for name, value in attrs.items():
        setattr(main, name, value)
    return main


class TestGoal:
    @image('combat/manual_cleared.webp')
    def test_two_looks(self, main: Combat):
        assert main.is_combat_executing()
        assert not main.is_combat_chest_goal()
        assert main.is_combat_chest_goal()

    @pytest.mark.parametrize('name', [
        'combat/manual_wave', 'combat/manual_approach', 'combat/manual_weapon_elite', 'combat/hud_xiaoyu',
        'combat/abyss_v_wave2', 'combat/objective_walk', 'combat/hud_auto_on'])
    def test_not_in_a_fight(self, name):
        main = fighter(frame(name))
        assert not main.is_combat_chest_goal()
        assert not main.is_combat_chest_goal()

    def test_unreadable_for_a_moment(self, monkeypatch):
        main = fighter(frame('combat/manual_cleared'))
        main.is_combat_chest_goal()
        assert main.is_combat_chest_goal()
        main.device.set_image(no_goal())
        assert main.is_combat_chest_goal()
        # Gone for good: the fight goes on
        main._chest_goal_seen = Timer(0).start()
        assert not main.is_combat_chest_goal()
        assert ('release',) in main.joystick.moves

    def test_back_after_one_unreadable_look(self):
        # JP 12-22: the look the goal line came back on went to the fight, which ran 3 s for the next wave
        main = fighter(frame('combat/manual_cleared'))
        main.is_combat_chest_goal()
        assert main.is_combat_chest_goal()
        main.device.set_image(no_goal())
        assert main.is_combat_chest_goal()
        main.device.set_image(frame('combat/manual_cleared'))
        assert main.is_combat_chest_goal()

    def test_one_walk_a_fight(self, monkeypatch):
        # A goal that comes and goes: the seconds of the walk go on, the stall does not start over
        main = fighter(frame('combat/manual_cleared'))
        resets = []
        monkeypatch.setattr(main, 'combat_progress_reset', lambda: resets.append(1))
        main.is_combat_chest_goal()
        assert main.is_combat_chest_goal()
        main.combat_chest_step()
        walk = main._chest_goal_timer
        for _ in range(2):
            main.device.set_image(no_goal())
            main._chest_goal_seen = Timer(0).start()
            assert not main.is_combat_chest_goal()
            main.device.set_image(frame('combat/manual_cleared'))
            assert not main.is_combat_chest_goal()
            assert main.is_combat_chest_goal()
            assert main.combat_chest_step() != 'timeout'
            assert main._chest_goal_timer is walk
        assert not resets
        main._chest_goal_timer = Timer(0).start()
        assert main.combat_chest_step() == 'timeout'


class TestWalk:
    def test_held_on_the_left(self, clock):
        # "21m", out of view on the left: the view turns there, nothing walks by an indicator that is held
        main = fighter(frame('combat/manual_cleared'))
        assert main.combat_chest_step() == 'walk'
        assert main.joystick.moves == [('turn', -45)]
        assert main.combat_chest_step() == 'walk'
        assert len(main.joystick.moves) == 1

    def test_held_while_walking(self, clock):
        # The character stands before the view turns
        main = fighter(frame('combat/manual_cleared'))
        main.joystick.steer(0)
        main.combat_chest_step()
        assert main.joystick.moves[1:] == [('release',)]
        for _ in range(2):
            clock.sleep(0.7)
            main.combat_chest_step()
        assert main.joystick.moves[2:] == [('turn', -45)]

    def test_further_away_twice(self, clock, monkeypatch):
        main = fighter(frame('combat/manual_cleared'))
        metres = iter([12, 13, 14, 14, 14])
        monkeypatch.setattr(chest_goal, 'chest_indicators',
                            lambda main: [ChestIndicator((900, 300), next(metres))])
        main.joystick.steer(0)
        moves = []
        for _ in range(5):
            clock.sleep(0.7)
            assert main.combat_chest_step() == 'walk'
            moves.append(main.joystick.moves[-1][0])
        # Stands, waits until the view stands still, turns to the chest
        assert moves == ['steer', 'steer', 'release', 'release', 'turn']

    def test_the_indicator_keeps_the_goal(self):
        # The goal line unreadable on the way, the indicator on screen: the fight does not go on
        main = fighter(frame('combat/manual_cleared'))
        main.is_combat_chest_goal()
        assert main.is_combat_chest_goal()
        main._chest_goal_seen.set(current=100)
        main.combat_chest_step()
        assert main._chest_goal_seen.current_time() < 50

    def test_the_indicator_alone_is_not_enough_for_ever(self):
        # The goal line unread for CHEST_LINE_LOST: the fight goes on although an indicator is on screen
        main = fighter(frame('combat/manual_cleared'))
        main.is_combat_chest_goal()
        assert main.is_combat_chest_goal()
        main.device.set_image(no_goal())
        main._chest_goal_seen.set(current=100)
        main._chest_line.set(current=100)
        main.combat_chest_step()
        assert not main.is_combat_chest_goal()

    def test_near(self):
        # JP: "4m", drawn over the kibo button, 31 degrees to the right: the view turns first
        from module.base.lang import set_game_lang
        set_game_lang('jp')
        try:
            shown = frame('dungeon/jp_cleared_by_hand').copy()
            # The goal line is masked on the archived frame: the template of a live one in its place
            goal = cv2.cvtColor(cv2.imread('assets/combat/state/COMBAT_CHEST_GOAL.jp.webp'), cv2.COLOR_BGR2RGB)
            shown[109:131, 24:151] = goal
            main = fighter(shown)
            assert not main.is_combat_chest_goal()
            assert main.is_combat_chest_goal()
            assert main.combat_chest_step() == 'walk'
            kind, degree = main.joystick.moves[-1]
            assert kind == 'turn' and 25 < degree < 35
        finally:
            set_game_lang('cn')

    def test_row(self, monkeypatch):
        monkeypatch.setattr(chest_goal, 'chest_indicators', lambda main: [])
        main = fighter(with_row())
        assert main.combat_chest_step() == 'interact'
        assert [str(b) for b in main.device.clicks] == ['INTERACT_DUNGEON_ROW']
        # Waits for the popup before a second tap
        assert main.combat_chest_step() == 'interact'
        assert len(main.device.clicks) == 1

    def test_row_waits_for_the_popup(self, monkeypatch, clock):
        monkeypatch.setattr(chest_goal, 'chest_indicators', lambda main: [])
        main = fighter(with_row())
        # Seconds since the look before, taps so far
        for seconds, taps in ((0, 1), (2.3, 1), (2, 1), (2, 2)):
            clock.sleep(seconds)
            assert main.combat_chest_step() == 'interact'
            assert len(main.device.clicks) == taps, seconds

    def test_a_row_far_from_the_chest_is_not_tapped(self):
        # 21 m away: the row belongs to something else
        main = fighter(with_row())
        assert main.combat_chest_step() == 'walk'
        assert not main.device.clicks

    def test_blocked(self, monkeypatch):
        monkeypatch.setattr(chest_goal, 'chest_indicators', lambda main: [ChestIndicator((660, 300), 12)])
        main = fighter(frame('combat/manual_cleared'))
        main.combat_chest_step()
        main._chest_walk.walked = 5
        main.combat_chest_step()
        assert ('jump',) in main.joystick.moves

    def test_no_indicator(self, monkeypatch):
        monkeypatch.setattr(chest_goal, 'chest_indicators', lambda main: [])
        main = fighter(frame('combat/manual_cleared'))
        assert main.combat_chest_step() == 'seek'
        assert not main.joystick.moves
        main._chest_seek = Timer(0).start()
        assert main.combat_chest_step() == 'seek'
        assert main.joystick.moves

    def test_timeout(self):
        main = fighter(frame('combat/manual_cleared'))
        main.combat_chest_step()
        main._chest_goal_timer = Timer(0).start()
        assert main.combat_chest_step() == 'timeout'


class TestExecute:
    def test_chest_opened(self):
        cleared = frame('combat/manual_cleared')
        main = fighter(*[cleared] * 6, frame('combat/chest'))
        # The clock of the stall is far over: a won fight does not stall
        main.combat_stall = -1
        main.combat_manual = True
        main.is_combat_chest_goal()
        assert main.combat_execute_end() is None
        main.combat_stall = 120
        assert main.combat_execute() is True
        assert main.combat_result == 'won'

    def test_card_of_a_reward_over_the_popup(self, monkeypatch):
        """
        12-23 08:54:58, 10202: won, the second tap on the chest opened the card before the loop saw the popup. Nothing
        in it closed the card, GameStuckError a minute later
        """
        cleared, card, chest = frame('combat/manual_cleared'), frame('kibo_grow/tip_uni'), frame('combat/chest')
        main = fighter(*[cleared] * 4, card)
        real = main.device.click

        def click(button):
            real(button)
            if str(button) == 'ITEM_DETAIL_CLOSE':
                main.device.frames = [chest]
        monkeypatch.setattr(main.device, 'click', click)
        assert main.combat_execute() is True
        assert main.combat_result == 'won'
        assert 'ITEM_DETAIL_CLOSE' in [str(b) for b in main.device.clicks]

    def test_no_stall_at_the_goal(self, monkeypatch):
        main = fighter(*[frame('combat/manual_cleared')] * 8, frame('combat/chest'))
        real = main.combat_chest_step

        def step():
            # From here on every second counts as a stall
            main.combat_stall = -1
            return real()
        main.combat_chest_step = step
        assert main.combat_execute() is True
        assert main.combat_result == 'won'

    def test_chest_out_of_reach(self, monkeypatch):
        monkeypatch.setattr(chest_goal, 'CHEST_WALK_SECONDS', 0)
        left = []
        main = fighter(frame('combat/manual_cleared'), combat_leave=lambda: left.append(1))
        assert main.combat_execute() == 'cleared'
        assert left and main.combat_result == 'won'

    def test_stall_without_the_goal(self):
        left = []
        main = fighter(frame('combat/manual_wave'), combat_stall=-1, combat_leave=lambda: left.append(1))
        assert main.combat_execute() is False
        assert left and main.combat_result == 'stalled'

    def test_defeat(self):
        main = fighter(frame('combat/manual_wave'), frame('combat/defeat'))
        assert main.combat_execute() is False
        assert main.combat_result == 'lost'


class TestCombat:
    """What combat() tells its caller"""

    def run(self, *results, back=True, reopen=False, **kwargs):
        main = Combat(config=Config('template', task='Dungeon'),
                      device=ScreenshotDevice(np.zeros((720, 1280, 3), np.uint8)))
        results = list(results)

        def execute():
            result = results.pop(0)
            main.combat_result = {False: 'lost', 'stalled': 'stalled'}.get(result, 'won')
            return False if result == 'stalled' else result

        def finish():
            main.combat_done += 1
            main.combat_claimed += 1
            return not results
        main.combat_prepare = lambda: bool(results)
        main.combat_execute = execute
        main.combat_finish = finish
        main.combat_defeat_exit = lambda: None
        main.combat_ready_wait = lambda: back
        main.combat_reopen = lambda: reopen
        main.combat(cost=30, **kwargs)
        return main, results

    def test_no_fight(self):
        main, _ = self.run()
        assert main.combat_result is None and not main.combat_defeated

    def test_won(self):
        main, _ = self.run(True, True)
        assert (main.combat_result, main.combat_claimed, main.combat_defeated) == ('won', 2, False)

    def test_chest_missed_once(self):
        main, _ = self.run('cleared', True)
        assert (main.combat_result, main.combat_claimed, main.combat_defeated) == ('won', 1, False)

    def test_chest_missed_twice_ends(self):
        main, left = self.run('cleared', 'cleared', True)
        assert left == [True]
        assert (main.combat_result, main.combat_claimed, main.combat_defeated) == ('won', 0, True)

    def test_chest_missed_world_instead_of_the_catalog(self):
        # KiboSkill 12-24 05:45: the game stayed in the world after the fight was left
        main, _ = self.run('cleared', True, back=False, reopen=True)
        assert (main.combat_result, main.combat_claimed, main.combat_defeated) == ('won', 1, False)

    def test_chest_missed_and_no_way_back(self):
        # Ends like the second missed chest, combat_prepare() would wait for the catalog until GameStuckError
        main, left = self.run('cleared', True, back=False)
        assert left == [True]
        assert (main.combat_result, main.combat_claimed, main.combat_defeated) == ('won', 0, True)

    def test_ready_wait(self, monkeypatch):
        main = Combat(config=Config('template', task='Dungeon'),
                      device=ScreenshotDevice(np.zeros((720, 1280, 3), np.uint8)))
        monkeypatch.setattr(main, 'loop', lambda **kwargs: iter(range(3)))
        shown = [False, False, True]
        monkeypatch.setattr(main, 'is_combat_ready', lambda: shown.pop(0))
        assert main.combat_ready_wait()
        shown = [False] * 3
        assert not main.combat_ready_wait()

    def test_lost_after_a_win(self):
        main, _ = self.run(True, False)
        assert (main.combat_result, main.combat_claimed, main.combat_defeated) == ('lost', 1, True)

    def test_stalled(self):
        main, _ = self.run('stalled')
        assert (main.combat_result, main.combat_defeated) == ('stalled', True)


class TestHudJP:
    @image('dungeon/jp_cleared_by_hand.webp')
    def test_hud_over_a_bright_background(self, main: Combat):
        # 挑戦目標 over the bright sky scored 0.83 (the other JP frames 0.9+): the HUD is still the HUD
        from module.base.lang import set_game_lang
        set_game_lang('jp')
        try:
            assert main.is_combat_executing()
        finally:
            set_game_lang('cn')


class TestAutoIdle:
    """Native auto battle that stands among the enemies (JP 告灵之章, 2026-12-22)"""

    @staticmethod
    def fight(monkeypatch, shown, step=3., **attrs):
        """
        Args:
            shown (list[str]): Frames, `step` seconds each, without any damage

        Returns:
            Combat, list[str]: The fight after them, the taps
        """
        main = fighter(*map(frame, shown), **attrs)
        main.combat_auto_exists = None
        now, taps = [1000.], []
        monkeypatch.setattr('time.time', lambda: now[0])
        monkeypatch.setattr(main, 'click_interval', lambda button, interval=0: taps.append(button.name))
        monkeypatch.setattr(main, 'combat_damage', lambda: 0)
        monkeypatch.setattr(main, 'is_combo', lambda: False)
        monkeypatch.setattr(main, 'handle_combat_approach', lambda: False)

        def end():
            now[0] += step
            return True if main.device.shown >= len(shown) else None
        monkeypatch.setattr(main, 'combat_execute_end', end)
        assert main.combat_execute() is True
        return main, taps

    @pytest.mark.parametrize('shown, by_hand', [
        (['combat/hud_auto_on'] * 24, True),
        # A boss that cannot be hurt for a while (CN 12-21, 33 s)
        (['combat/hud_auto_on'] * 15, False),
        # The way to the wave does not count
        (['combat/hud_standby'] * 12 + ['combat/hud_auto_on'] * 15, False),
        (['combat/hud_standby'] * 12 + ['combat/hud_auto_on'] * 24, True)])
    def test_taken_by_hand(self, monkeypatch, shown, by_hand):
        main, taps = self.fight(monkeypatch, shown)
        assert bool(main.swings) == by_hand
        assert bool(taps) == by_hand and set(taps) <= {'COMBAT_AUTO_OFF'}

    def test_main_quest_keeps_auto(self, monkeypatch):
        from tasks.dungeon.main_quest_clear import MainQuestClear
        main, _ = self.fight(monkeypatch, ['combat/hud_auto_on'] * 24,
                             combat_auto_patience=MainQuestClear.combat_auto_patience)
        assert not main.swings

    @pytest.mark.parametrize('patience, steps', [(60, False), (0, True)])
    def test_chest_left_by_auto(self, monkeypatch, patience, steps):
        # Auto battle that does not walk to the chest: the goal stands, no popup
        main = fighter(frame('combat/hud_auto_on'), *[frame('combat/manual_cleared')] * 12)
        main.combat_auto_exists = None
        made = []
        monkeypatch.setattr(main, 'combat_chest_step', lambda: made.append(1) or 'walk')
        monkeypatch.setattr('tasks.combat.combat.AUTO_CHEST', patience)
        monkeypatch.setattr(main, 'combat_execute_end', lambda: True if main.device.shown > 10 else None)
        assert main.combat_execute() is True
        assert bool(made) == steps

    @image('combat/jp_auto_combo.webp')
    def test_combo_is_progress(self, main: Combat, monkeypatch):
        import tasks.combat.state as state
        now = [0.]
        monkeypatch.setattr(state.time, 'time', lambda: now[0])
        main.combat_progress_reset()
        for t in range(0, 150, 3):
            now[0] = float(t)
            assert main.combat_progress_update() == 0.
        # Hits at a dummy are no step of a lesson
        main.combat_combo_progress = False
        now[0] = 200.
        assert main.combat_progress_update() > 50
        from tasks.training.training import TrainingFight
        from tasks.trial.trial import TrialFight
        assert not TrainingFight.combat_combo_progress and not TrialFight.combat_combo_progress


class TestClosedPopup:
    """A tap beside the chest popup closes it, the claim was counted without a tap on it (JP, 2026-12-22)"""

    @pytest.mark.parametrize('step, claimed, done, resource', [('interact', 3, 3, 10), ('timeout', 0, 0, 100)])
    def test_opened_again(self, monkeypatch, step, claimed, done, resource):
        chest, cleared = frame('combat/chest'), frame('combat/manual_cleared')
        main = fighter(chest, *[cleared] * 5, *([chest] * 3 if claimed else []), cleared)
        # The walk of the fight took its seconds
        main._chest_goal_timer = Timer(0).start()
        steps, decisions = [], []

        def decide():
            decisions.append(1)
            if len(decisions) == 1:
                # Closed while the price is read
                main.device.screenshot()
            main.combat_done += 3
            main.combat_claimed += 3
            main.combat_resource -= 90
            return True

        def walk():
            steps.append(main._chest_goal_timer)
            return step
        monkeypatch.setattr(main, '_combat_chest_decide', decide)
        monkeypatch.setattr(main, 'combat_chest_step', walk)
        monkeypatch.setattr(main, 'appear_then_click', lambda button, interval=0: main.appear(button))
        monkeypatch.setattr(main, 'is_combat_ready', lambda: main.device.shown > 11)
        main.combat_done = main.combat_claimed = 0
        main.combat_resource = 100
        assert main.combat_finish()
        assert steps and steps[0] is None
        # The new popup may be back at 1x: decided on again, counted once
        assert len(decisions) == (2 if claimed else 1)
        assert (main.combat_claimed, main.combat_done, main.combat_resource) == (claimed, done, resource)

    def test_stage_ends_on_the_way_back(self, monkeypatch):
        # The result page comes while she walks to the chest: the finger is lifted before the first tap on it
        chest, cleared, result = map(frame, ('combat/chest', 'combat/manual_cleared', 'combat/result'))
        main = fighter(chest, *[cleared] * 5, *[result] * 3, cleared)
        moves = main.joystick.moves

        def decide():
            main.device.screenshot()
            return True

        def tap(button, interval=0):
            shown = main.appear(button)
            if shown:
                moves.append(('tap', button.name))
            return shown
        monkeypatch.setattr(main, '_combat_chest_decide', decide)
        monkeypatch.setattr(main, 'combat_chest_step', lambda: moves.append(('walk',)) or 'walk')
        monkeypatch.setattr(main, 'appear_then_click', tap)
        monkeypatch.setattr(main, 'is_combat_ready', lambda: main.device.shown > 8)
        assert main.combat_finish()
        walked = max(i for i, move in enumerate(moves) if move == ('walk',))
        assert moves[walked + 1] == ('release',)
        assert ('tap', 'RESULT_BACK') in moves[walked + 2:]

    @pytest.mark.parametrize('claim', [True, False])
    def test_card_of_a_reward_over_it(self, monkeypatch, claim):
        """
        12-23 05:49:12 the second tap on the chest came as its popup opened and showed the card of a reward, the
        answer went to the card: stuck until the restart at 05:50:14, the chest was neither claimed nor left
        """
        chest, card, cleared = frame('combat/chest'), frame('kibo_grow/tip_uni'), frame('combat/manual_cleared')
        main = fighter(chest)
        clicks = []
        answer = 'CHEST_CLAIM' if claim else 'CHEST_DECLINE'

        def tap(button, interval=0):
            if not main.appear(button):
                return False
            clicks.append(button.name)
            # The card is there with the first answer, below it the popup still waits
            main.device.set_image({1: card, 2: chest}.get(len(clicks), cleared))
            return True
        monkeypatch.setattr(main.device, 'screenshot', lambda: main.device.image)
        monkeypatch.setattr(main, '_combat_chest_decide', lambda: claim)
        monkeypatch.setattr(main, 'appear_then_click', tap)
        monkeypatch.setattr(main, 'is_combat_ready', lambda: len(clicks) >= 3)
        assert main.combat_finish()
        assert clicks == [answer, 'ITEM_DETAIL_CLOSE', answer]

    def test_mvp_page_on_any_scenery(self, monkeypatch, clock):
        """
        12-23 07:27, a won 危机讨伐: one click on the MVP page that did nothing, then 战斗统计 was not seen again before
        the scenery behind it, stuck for 60 s
        """
        mvp = frame('crisis/mvp').copy()
        # What lies behind the half transparent button
        mvp[80:120, 1140:1245] = np.random.default_rng(1).integers(0, 255, (40, 105, 3), dtype=np.uint8)
        main = fighter(mvp)
        clicks = []
        main.device.screenshot = lambda: clock.tick(0.5)
        main.device.click = lambda button, **kwargs: clicks.append(button.name)
        monkeypatch.setattr(main, 'is_combat_ready', lambda: len(clicks) >= 3)
        assert not main.appear(CRISIS_STATISTICS)
        assert main.combat_finish()
        assert clicks == ['CRISIS_RESULT_NEXT'] * 3

    @staticmethod
    def back(monkeypatch, clock, screens):
        """The result page of 危机讨伐, (seconds since its 返回, screen), the page of the stage after the last one"""
        main = fighter(frame('crisis/result'))
        seen = {'clicks': [], 'kept': [], 'since': None, 'stuck': 0.}

        def screenshot():
            clock.tick(0.5)
            if seen['since'] is None:
                return
            seen['stuck'] = max(seen['stuck'], clock.now - seen['clear'])
            passed = clock.now - seen['since']
            main.device.set_image(next((screen for until, screen in screens if passed < until), screens[-1][1]))

        def click(button, **kwargs):
            seen['clicks'].append(button.name)
            seen['clear'] = clock.now
            if button.name == 'CRISIS_RESULT_BACK':
                seen['since'] = clock.now
        main.device.screenshot, main.device.click = screenshot, click
        main.device.stuck_record_clear = lambda: seen.update(clear=clock.now)
        monkeypatch.setattr('tasks.combat.combat.save_frame', lambda *args, **kwargs: seen['kept'].append(args[2]))
        monkeypatch.setattr('tasks.base.rescue.save_frame', lambda *args, **kwargs: '')
        monkeypatch.setattr(main, '_rescue_blank', lambda: False)
        end = screens[-1][0]
        monkeypatch.setattr(main, 'is_combat_ready', lambda: seen['since'] is not None
                            and clock.now - seen['since'] >= end)
        return main, seen

    def test_long_loading_after_the_result(self, monkeypatch, clock):
        # Loading for 100 s: the end of any wait, 60 s, is not reached, nothing is tapped
        loading = np.full((720, 1280, 3), 240, np.uint8)
        logo = frame_of('assets/base/page/LOADING_HOUSE.webp')
        loading[592:648, 556:724] = logo
        main, seen = self.back(monkeypatch, clock, [(100, loading)])
        assert main.combat_finish()
        assert seen['clicks'] == ['CRISIS_RESULT_BACK'] and not seen['kept'] and seen['stuck'] < 5

    def test_world_without_buttons_after_a_long_loading(self, monkeypatch, clock):
        # 12-24 11:53: 39 s of loading, a look at the world without its buttons, then the page of the stage
        loading = np.full((720, 1280, 3), 240, np.uint8)
        loading[592:648, 556:724] = frame_of('assets/base/page/LOADING_HOUSE.webp')
        arrival = np.full((720, 1280, 3), 90, np.uint8)
        main, seen = self.back(monkeypatch, clock, [(39, loading), (42, arrival)])
        assert main.combat_finish()
        assert not seen['kept'] and seen['clicks'] == ['CRISIS_RESULT_BACK']
        # It stays: kept 15 s after the loading
        main, seen = self.back(monkeypatch, clock, [(39, loading), (70, arrival)])
        kept = []
        monkeypatch.setattr('tasks.combat.combat.save_frame',
                            lambda *args, **kwargs: kept.append(clock.now - seen['since']))
        assert main.combat_finish()
        assert len(kept) == 1 and 53 < kept[0] < 57

    def test_the_game_stays_in_the_world(self, monkeypatch, clock):
        # The page of the stage does not come back: no wait for it until the game is restarted
        main, seen = self.back(monkeypatch, clock, [(100, frame('base/world_day'))])
        assert main.combat_finish()
        assert clock.now - seen['since'] < 15 and seen['clicks'] == ['CRISIS_RESULT_BACK']

    def test_unknown_screen_after_the_result(self, monkeypatch, clock):
        # Kept on a frame once, then what closes it is looked for, before the 60 s are over
        main, seen = self.back(monkeypatch, clock, [(55, np.full((720, 1280, 3), 90, np.uint8))])
        looked = []
        monkeypatch.setattr(main, '_rescue_click', lambda: looked.append(clock.now - seen['since']) or '')
        assert main.combat_finish()
        assert seen['kept'] == ['return_unknown'] and 34 < looked[0] < 40

    def test_toggle_is_left_alone(self):
        main = fighter(frame('combat/hud_auto_off'))
        main._auto_off_timer = Timer(0).start()
        out = frame('combat/hud_auto_off').copy()
        out[105:136, 20:260] = frame('combat/manual_cleared')[105:136, 20:260]
        main.device.set_image(out)
        assert not main.handle_combat_auto()
