"""The end of a fight won by hand: the goal 打开宝箱 is a win, the walk to its chest, and what the caller is told"""
import cv2
import numpy as np
import pytest
from alasio.base.timer import Timer
from alasio.testing.screenshot import image
from alasio.testing.screenshot_device import ScreenshotDevice

from module.config.config import Config
from tasks.chest.indicator import ChestIndicator
from tasks.combat import chest_goal
from tasks.combat.combat import Combat


def frame(name):
    data = cv2.imread(f'collection/{name}.webp')
    assert data is not None, name
    return cv2.cvtColor(data, cv2.COLOR_BGR2RGB)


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
        main.combat_chest_step()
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
        # JP: "4m", drawn over the kibo button, 22 degrees to the right: the view turns first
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
            assert kind == 'turn' and 10 < degree < 25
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

    def test_a_row_far_from_the_chest_is_not_tapped(self):
        # 21 m away: the row belongs to something else
        main = fighter(with_row())
        assert main.combat_chest_step() == 'walk'
        assert not main.device.clicks

    def test_blocked(self, monkeypatch):
        monkeypatch.setattr(chest_goal, 'chest_indicators', lambda main: [ChestIndicator((660, 300), 12)])
        main = fighter(frame('combat/manual_cleared'))
        main.combat_chest_step()
        main._chest_walked = 5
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

    def run(self, *results, **kwargs):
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
