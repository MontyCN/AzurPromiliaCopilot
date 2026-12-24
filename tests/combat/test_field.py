import os
import time

import pytest

from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from module.config.config import Config

from tasks.combat.boss_catch import BossBar
from tasks.combat.field import (
    KIBO_AWAY_TRIES, KIBO_QUIET, KIBO_QUIET_FIGHT, KIBO_RING_CENTER, KIBO_RING_RADIUS, FieldCombat, ring_fill)
from tests.sim import SimDevice


class TestFieldHud:
    @image('combat/team_s1_start.webp')
    def test_kibo_ready(self, main: FieldCombat):
        # World HUD, both rings full: the kibo skill above the character skill, the ultimate left of the attack
        assert main.is_kibo_ready()
        assert main.is_ultimate_ready()

    @image('combat/team_t00.webp')
    def test_ultimate_charging(self, main: FieldCombat):
        # The ultimate (the protagonist's compass glyph) a quarter lit, still charging; the kibo (its leaf mask) full
        assert 0.1 < main.control_ultimate_fill() < 0.5
        assert not main.is_ultimate_ready()
        assert ring_fill(main.device.image, KIBO_RING_CENTER, KIBO_RING_RADIUS) > 0.9
        assert main.is_kibo_ready()

    @image('combat/joint_button.webp')
    def test_kibo_charging(self, main: FieldCombat):
        # 星结合击 lesson: the kibo ring three quarters lit, the ultimate full
        assert 0.5 < main.control_kibo_fill() < 0.9
        assert not main.is_kibo_ready()
        assert main.is_ultimate_ready()

    @image('combat/lunge.webp')
    def test_no_kibo(self, main: FieldCombat):
        # A 训练 lesson fights without kibo: nothing above the skill, the ultimate ring (left of the attack) full
        assert main.control_kibo_fill() < 0.1
        assert main.is_ultimate_ready()

    @image('abyss/jp_fight_hud.webp')
    def test_jp_layout(self, main: FieldCombat):
        # JP: the same cluster, 涂山小玉's fan ultimate left of the attack, the butterfly kibo above the skill
        assert main.is_ultimate_ready()
        assert main.is_kibo_ready()

    @image('combat/team_s1_start.webp')
    def test_world_idle(self, main: FieldCombat):
        # Native auto battle on, nothing in reach: not a fight for the walk
        assert main.is_auto_standby()
        assert not main.is_world_combat()


class TestCombo:
    @image('combat/field_combo.webp')
    def test_field_fight(self, main: FieldCombat):
        # 倚风林地, a Lv.14 creature provoked by the field fight: the COMBO counter is the sign,
        # its bar is too small at this distance
        assert main.is_combo()

    @image('combat/field_after.webp')
    def test_field_after(self, main: FieldCombat):
        # The creature is gone, loot toasts, the counter faded
        assert not main.is_combo()

    @image('combat/combo_dungeon.webp')
    def test_dungeon(self, main: FieldCombat):
        assert main.is_combo()

    @image('combat/team_s1_start.webp')
    def test_world_idle(self, main: FieldCombat):
        assert not main.is_combo()

    @image('combat/stall_28404.webp')
    def test_no_hits(self, main: FieldCombat):
        assert not main.is_combo()


class SwitchClock:
    """Seconds since the last switch, for field_switch()"""

    def __init__(self, since):
        self.since = since
        self.resets = 0

    def current_time(self):
        return self.since

    def reset(self):
        self.resets += 1


class TestSwitch:
    @image('combat/team_s1_start.webp')
    def test_switch(self, main: FieldCombat):
        from tasks.combat.field import SWITCH_INTERVAL
        # The offline device keeps no record of repeated clicks
        main.device.click_record_remove = lambda button: None
        # Just switched: wait, whatever the HP
        main._field_switch = SwitchClock(1)
        assert not main.field_switch(0.1)
        # HP fine, or not on screen: the next member at its time only
        main._field_switch = SwitchClock(10)
        assert not main.field_switch(0.9)
        assert not main.field_switch(None)
        main._field_switch = SwitchClock(SWITCH_INTERVAL + 1)
        assert main.field_switch(None)
        # Low: at once
        main._field_switch = SwitchClock(10)
        assert main.field_switch(0.3)
        assert str(main.device.clicks[-1]) == 'TEAM_SIDE_TOP'
        assert main._field_switch.resets == 1


class TestRotation:
    @image('combat/team_s1_start.webp')
    def test_rotation(self, main: FieldCombat):
        # Side portraits are the other two in team order: top and bottom by turns, so the third member comes in
        from tasks.combat.field import SWITCH_INTERVAL
        main.device.click_record_remove = lambda button: None
        taps = []
        for _ in range(3):
            main._field_switch = SwitchClock(SWITCH_INTERVAL + 1)
            assert main.field_switch(0.9)
            taps.append(str(main.device.clicks[-1]))
        assert taps == ['TEAM_SIDE_TOP', 'TEAM_SIDE_BOTTOM', 'TEAM_SIDE_TOP']

    @image('combat/team_t00.webp')
    def test_low_takes_healthiest(self, main: FieldCombat):
        # The top member was swapped out a moment ago (no reading), the bottom one is at full HP
        main.device.click_record_remove = lambda button: None
        main._field_switch = SwitchClock(10)
        assert main.field_switch(0.2)
        assert str(main.device.clicks[-1]) == 'TEAM_SIDE_BOTTOM'


class TestFarBar:
    @image('combat/field_elite.webp')
    def test_top_bar_is_no_distance(self, main: FieldCombat):
        # An elite nearly beaten: its bar at the top is short, the elite is not far
        from tasks.combat.enemy import EnemyBar
        held = []
        main.joystick_hold = lambda dx, dy, duration=2.0: held.append((dx, dy))
        main.control_release = lambda: None
        assert not main.field_far_walk([EnemyBar(566, 47, 40, 8)])
        assert held == []
        # A thin floating bar high on the screen: a mob far away, walk toward it
        assert main.field_far_walk([EnemyBar(900, 200, 30, 2)])
        assert len(held) == 1 and held[0][0] > 0
        # A far mob in the background while an elite or a close enemy is already on screen: stay and fight
        held.clear()
        assert not main.field_far_walk([EnemyBar(566, 47, 40, 8), EnemyBar(900, 200, 30, 2)])
        assert not main.field_far_walk([EnemyBar(600, 350, 80, 6), EnemyBar(900, 200, 30, 2)])
        assert held == []


class TestKiboGuard:
    """
    The owner's rule: a special kibo (异色 / 星彩 / 珍迹 / 特殊奇波) is never attacked. Field fights attack only what
    fights, run away from a kibo name plate next to a fight, and press nothing near a special kibo.
    """

    @image('kibo/plate_world_night.webp')
    def test_plate(self, main: FieldCombat):
        # A 嘟噜 Lv.9 at night on the world HUD: its plate is next to the character
        plates = main.field_kibo_plates()
        assert len(plates) == 1 and abs(plates[0].icon[0] - 517) <= 4

    @image('combat/abyss_hud_icon.webp')
    def test_hud_icon(self, main: FieldCombat):
        # A skill button of the HUD looks like the icon of a plate (0.71), it is no kibo
        assert main.field_kibo_plates() == []

    @image('combat/field_elite.webp')
    def test_elite(self, main: FieldCombat):
        # An elite in its fight: its bar at the top, no plate
        assert main.field_kibo_plates() == []

    @image('combat/abyss_kibo_enemies.webp')
    def test_kibo_enemies(self, main: FieldCombat):
        # 日渡尘影 IV before its fight: kibo enemies carry plates until they fight (dungeon fights have no guard). Two
        # of the seven with the icon of a species caught before
        assert len(main.field_kibo_plates()) == 7


class Screens(SimDevice):
    """Frames for field_fight(): one screenshot or a callable returning one per look"""
    screenshot_cost = 1.

    def __init__(self, clock, frame):
        self.frame = frame
        super().__init__(clock)

    def render(self):
        return self.frame() if callable(self.frame) else self.frame

    def screenshot_interval_set(self, interval=None):
        pass

    def stuck_record_clear(self):
        pass


@pytest.fixture
def clock(clock, monkeypatch):
    """
    field_fight() and the controller also read time.time(). The real one made these tests depend on the machine: here
    every look takes 0.2 s of it, as on a fast one, while the Timers see the second of Screens.screenshot_cost.
    """
    monkeypatch.setattr(time, 'time', lambda: 1_800_000_000. + clock.now * 0.2)
    return clock


def field(clock, frame, special=None):
    main = FieldCombat(config=Config('template', task='WorldFight'), device=Screens(clock, frame))
    main.device.click_record_remove = lambda button: None
    main.inputs = []
    main.joystick_hold = lambda dx, dy, duration=2.0: main.inputs.append(('hold', round(dx), round(dy)))
    main.field_attack = lambda taps=3: main.inputs.append(('attack', taps))
    main.field_tap = lambda button: main.inputs.append(('tap', str(button)))
    main.field_special_kibo = special if callable(special) else (lambda: special)
    # The controller of the fight by hand: its taps and holds recorded, no frame thread, no record file
    main.control_tap = lambda button: main.inputs.append(
        ('attack', 1) if isinstance(button, tuple) else ('tap', str(button)))

    def _hold():
        if not main._control_held:
            main._control_held = True
            main.inputs.append(('hold-attack',))

    def _release():
        if main._control_held:
            main._control_held = False
            main.inputs.append(('release-attack',))

    main.control_hold = _hold
    main.control_release = _release
    main._control_grab = lambda: None
    main._control_ungrab = lambda: None
    main._control_open_log = lambda: None
    return main


def frame(name):
    return image_load(os.path.join(os.path.dirname(__file__), '..', '..', 'collection', f'{name}.webp'))


class TestKiboFight:
    def test_kibo_only(self, clock):
        # A kibo grazing next to the character and nothing fighting: nothing is attacked, the look around walks
        main = field(clock, frame('kibo/plate_world_night'))
        assert main.field_fight(timeout=120) == 'none'
        assert main.inputs and all(kind == 'hold' for kind, *_ in main.inputs)

    def test_fight_next_to_kibo(self, clock):
        # The elite fights with a kibo plate next to the character (the plate of the night frame laid over the
        # elite frame): away from it, never a lock or an attack, then the fight is left
        screen = frame('combat/field_elite').copy()
        screen[300:400, 440:600] = frame('kibo/plate_world_night')[300:400, 440:600]
        main = field(clock, screen)
        assert main.field_kibo_plates()
        assert main.field_fight(timeout=120) == 'avoid'
        assert [kind for kind, *_ in main.inputs] == ['hold'] * KIBO_AWAY_TRIES
        # Away from a plate left of the middle: to the right and back
        assert all(dx > 0 and dy > 0 for _, dx, dy in main.inputs)

    def test_special_kibo(self, clock):
        # A special kibo known near: no input of the fight at all, straight back, then left
        main = field(clock, frame('combat/field_elite'), special=(310., -140.))
        assert main.field_fight(timeout=120) == 'avoid'
        assert [kind for kind, *_ in main.inputs] == ['hold'] * KIBO_AWAY_TRIES
        assert all(dx == 0 and dy > 0 for _, dx, dy in main.inputs)

    def test_elite(self, clock):
        # The elite alone: locked and attacked as before
        main = field(clock, frame('combat/field_elite'))
        main.field_fight(timeout=4)
        kinds = [kind for kind, *_ in main.inputs]
        assert ('tap', 'FIGHT_LOCKON') in main.inputs and 'attack' in kinds

    def test_hold_released_on_kibo_plate(self, clock):
        # A held attack is lifted immediately on the first frame a kibo plate appears, before any run away
        elite = frame('combat/field_elite')
        elite_kibo = elite.copy()
        elite_kibo[300:400, 440:600] = frame('kibo/plate_world_night')[300:400, 440:600]
        seq = [elite] * 6 + [elite_kibo] * 10
        idx = [0]

        def next_frame():
            im = seq[min(idx[0], len(seq) - 1)]
            idx[0] += 1
            return im

        main = field(clock, next_frame)
        main.control_attack = 'hold'
        assert main.field_fight(timeout=30) == 'avoid'
        assert ('hold-attack',) in main.inputs
        hold_idx = main.inputs.index(('hold-attack',))
        rel_idx = main.inputs.index(('release-attack',))
        away_idx = next(i for i, item in enumerate(main.inputs) if item[0] == 'hold')
        # Released before running away, and no attacks/skills after the release
        assert hold_idx < rel_idx < away_idx
        assert not main._control_held
        assert all(item[0] == 'hold' for item in main.inputs[rel_idx + 1:])

    def test_hold_released_on_special_kibo_and_end(self, clock):
        # Held attack is also lifted immediately when a special kibo nears or when the fight goes idle
        elite = frame('combat/field_elite')
        clean = frame('combat/team_s1_start')
        frames = [elite] * 6 + [clean] * 10
        idx = [0]

        def next_frame():
            im = frames[min(idx[0], len(frames) - 1)]
            idx[0] += 1
            return im

        main = field(clock, next_frame)
        main.control_attack = 'hold'
        assert main.field_fight(timeout=30) == 'win'
        assert ('hold-attack',) in main.inputs and ('release-attack',) in main.inputs
        assert not main._control_held

        # Special kibo appears mid-hold: released before the first kibo_away run
        idx[0] = 0
        near = [None] * 6 + [('special_kibo', 310., -140., 1)] * 10
        s_idx = [0]

        def next_special():
            v = near[min(s_idx[0], len(near) - 1)]
            s_idx[0] += 1
            return v

        main2 = field(clock, lambda: elite, special=next_special)
        main2.control_attack = 'hold'
        assert main2.field_fight(timeout=30) == 'avoid'
        rel_idx = main2.inputs.index(('release-attack',))
        away_idx = next(i for i, item in enumerate(main2.inputs) if item[0] == 'hold')
        assert rel_idx < away_idx
        assert not main2._control_held

    def test_reengage_after_kibo_away_preserves_team_and_relocks(self, clock):
        # Running away from a kibo and re-engaging preserves the learned team, avoids attacking on the kibo frames,
        # and re-locks onto the enemy once safe
        elite = frame('combat/field_elite')
        elite_kibo = elite.copy()
        elite_kibo[300:400, 440:600] = frame('kibo/plate_world_night')[300:400, 440:600]
        seq = [elite] * 6 + [elite_kibo] * 3 + [elite] * 6
        idx = [0]

        def next_frame():
            im = seq[min(idx[0], len(seq) - 1)]
            idx[0] += 1
            return im

        main = field(clock, next_frame)
        main.field_fight(timeout=14)
        team_obj = main._control_team
        away_idx = next(i for i, item in enumerate(main.inputs) if item[0] == 'hold')
        lock_indices = [i for i, item in enumerate(main.inputs) if item == ('tap', 'FIGHT_LOCKON')]
        assert any(i < away_idx for i in lock_indices)
        assert any(i > away_idx for i in lock_indices)
        assert main._control_team is team_obj

    def test_field_fight_runs_zero_hud_ocr(self, clock, monkeypatch):
        # Open-world field fights have no stage clock or wave counter: zero OCR calls to CombatClock / CombatWave /
        # CombatDamage even if control_record_ocr was enabled on the instance
        import tasks.combat.controller as controller_module
        elite = frame('combat/field_elite')
        clean = frame('combat/team_s1_start')
        frames = [elite] * 8 + [clean] * 10
        idx = [0]

        def next_frame():
            im = frames[min(idx[0], len(frames) - 1)]
            idx[0] += 1
            return im

        ocr_calls = []

        class _NoOcr:
            def __init__(self, *args, name='', **kwargs):
                self.name = name

            def ocr_single_line(self, image):
                ocr_calls.append(self.name)
                return ''

        monkeypatch.setattr(controller_module, 'Ocr', _NoOcr)
        monkeypatch.setattr(controller_module, 'Digit', _NoOcr)

        main = field(clock, next_frame)
        main.control_record_ocr = True
        reader_calls = []
        main.control_clock = lambda: reader_calls.append('clock')
        main.control_wave = lambda: reader_calls.append('wave')
        main.control_damage = lambda: reader_calls.append('damage')

        assert main.field_fight(timeout=30) == 'win'
        assert ocr_calls == []
        assert reader_calls == []


class TestWorldGuard:
    def test_census(self, monkeypatch):
        # WorldFight asks the census of the big map for a special kibo within 40 m of its minimap fix, of the last day
        import time
        import tasks.combat.field as field_module
        from tasks.combat.field import FieldWorldGuard

        calls = []

        def near(config, plane, position, metres=40., since=0):
            calls.append((plane, position, metres, since))
            return ('special_kibo', 310., -140., 1_800_000_000) if position == (305., -141.) else None

        monkeypatch.setattr(field_module, 'special_kibo_near', near)
        guard = FieldWorldGuard()
        guard.special_look_now = lambda: None
        guard.config = 'template'
        guard.minimap = type('Minimap', (), {'plane': 100000, 'position': (305., -141.)})()
        assert guard.field_special_kibo()[0] == 'special_kibo'
        plane, position, metres, since = calls[-1]
        assert (plane, metres) == (100000, 40.)
        assert abs(since - (time.time() - 86400)) < 5
        # Far from it: nothing near
        guard.minimap.position = (100., 100.)
        assert guard.field_special_kibo() is None
        # No fix of the minimap: the census cannot tell
        guard.minimap.position = None
        assert guard.field_special_kibo() is None

    def test_minimap_refreshes_when_stale(self, monkeypatch):
        # During a field fight/walk, minimap.update keeps position current so walking into 40 m of a special kibo
        # cannot hide behind a stale pre-fight position
        import time
        import tasks.combat.field as field_module
        from tasks.combat.field import FieldWorldGuard
        from tasks.story.story import StoryQuest
        from tasks.stroll.stroll import Stroll

        assert issubclass(StoryQuest, FieldWorldGuard)
        assert issubclass(Stroll, FieldWorldGuard)

        updated = []

        class Mini:
            plane = 100000
            map = object()
            position = (100., 100.)
            position_time = time.time() - 2.0

            def update(self, image, rotation=True):
                updated.append(rotation)
                self.position = (305., -141.)
                self.position_time = time.time()

        def near(cfg, pl, pos, metres=40., since=0):
            return ('special_kibo', 310., -140., 1) if pos == (305., -141.) else None

        monkeypatch.setattr(field_module, 'special_kibo_near', near)
        guard = FieldWorldGuard()
        guard.special_look_now = lambda: None
        guard.config = 'template'
        guard.minimap = Mini()
        guard.device = type('Dev', (), {'image': frame('combat/field_elite')})()
        assert guard.field_special_kibo()[0] == 'special_kibo'
        assert updated == [False]
        # Fresh position skips redundant minimap.update() on back-to-back looks
        assert guard.field_special_kibo()[0] == 'special_kibo'
        assert updated == [False]



def no_kibo():
    """The world HUD without the 嘟噜 Lv.9 that stands there"""
    screen = frame('combat/team_s1_start').copy()
    screen[312:356, 600:690] = screen[312:313, 600:690]
    return screen


class TestProvoke:
    def test_enemies_without_a_sign(self, clock):
        # A quest fight: enemies stand here, no kibo plate and no HP bar. Locked on to, nothing says they are enemies
        main = field(clock, no_kibo())
        main.field_fight(timeout=1, provoke=True)
        assert ('tap', 'FIGHT_LOCKON') in main.inputs
        assert all(kind != 'attack' for kind, *_ in main.inputs)

    @pytest.mark.parametrize('gone', [1, 2, 3])
    def test_kibo_out_of_the_picture(self, clock, gone):
        # Live 12-23: 木兜兜 on five looks, none on the sixth, three attack presses
        looks = iter([frame('combat/team_s1_start')] * 5 + [no_kibo()] * gone)
        main = field(clock, lambda: next(looks, frame('combat/team_s1_start')))
        main.field_fight(timeout=2, provoke=True)
        assert all(kind == 'hold' for kind, *_ in main.inputs)

    @pytest.mark.parametrize('limit, more, looks', [(5, 2, 3), (2, 9, 2)])
    def test_the_task_looks_on(self, clock, limit, more, looks):
        # Nothing is locked on: the task turns and walks at once, until it has nothing more to look for
        main = field(clock, no_kibo())
        main.FIELD_LOOKS, seen = limit, []
        main.field_look_on = lambda: seen.append(time.time()) or len(seen) <= more
        start = time.time()
        assert main.field_fight(timeout=60, provoke=True) == 'none'
        assert len(seen) == looks and time.time() - start < 5 * (looks + 1)
        assert all(kind == 'tap' for kind, *_ in main.inputs)

    def test_a_bar_on_its_first_look(self, clock, monkeypatch):
        # A fight starts on the look that would have ended the visit
        import tasks.combat.field as field_module
        main, looks, real = field(clock, no_kibo()), [], field_module.enemy_bars
        bar = real(frame('combat/field_elite'))[:1]
        assert bar

        def bars(image):
            looks.append(1)
            main._field_idle = True
            return bar if len(looks) >= 3 else []

        monkeypatch.setattr(field_module, 'enemy_bars', bars)
        main.FIELD_LOOKS = 100
        main.field_look_on = lambda: len(looks) < 3
        assert main.field_fight(timeout=5, provoke=True) != 'none'

    def test_kibo_seen_by_the_fight_before(self, clock):
        main = field(clock, frame('combat/team_s1_start'))
        main.field_fight(timeout=1, provoke=True)
        main.device.frame = no_kibo()
        main.field_fight(timeout=1, provoke=True)
        assert all(kind == 'hold' for kind, *_ in main.inputs)
        # Long gone
        clock.tick(KIBO_QUIET * 5)
        main.field_fight(timeout=1, provoke=True)
        assert ('tap', 'FIGHT_LOCKON') in main.inputs

    def test_special_kibo_on_one_look(self, clock):
        looks = iter([(310., -140.)])
        main = field(clock, no_kibo(), special=lambda: next(looks, None))
        main.field_fight(timeout=2, provoke=True)
        assert all(kind == 'hold' for kind, *_ in main.inputs)

    @pytest.mark.parametrize('locked', [True, False])
    def test_kibo_locked_on_to(self, clock, locked):
        # The lock took one from outside of the picture: it is let go, nothing is pressed
        looks = iter([no_kibo()])
        main = field(clock, lambda: next(looks, frame('combat/team_s1_start')))
        main.is_field_locked_on = lambda image=None: locked and bool(main.inputs)
        main.field_fight(timeout=2, provoke=True)
        assert main.inputs.count(('tap', 'FIGHT_LOCKON')) == 1 + locked
        assert all(kind != 'attack' for kind, *_ in main.inputs)

    def test_ground_that_looks_like_a_lock(self, clock):
        # Gold before the tap too: a tap to let go could lock on to the kibo
        looks = iter([no_kibo()])
        main = field(clock, lambda: next(looks, frame('combat/team_s1_start')))
        main.is_field_locked_on = lambda image=None: True
        main.field_fight(timeout=2, provoke=True)
        assert main.inputs.count(('tap', 'FIGHT_LOCKON')) == 1

    @pytest.mark.parametrize('sign', ['is_combo', 'is_auto_fighting'])
    def test_no_bar_after_a_kibo(self, clock, sign):
        # COMBO or native auto battle shows a fight, no bar, and the kibo of a look ago is out of the picture
        looks = iter([frame('combat/team_s1_start')] * 3)
        main = field(clock, lambda: next(looks, no_kibo()))
        setattr(main, sign, lambda: True)
        steps = []
        main.control_step = lambda bars, **kw: steps.append(time.time() - main._field_kibo_at) or 'attack'
        main.field_switch = lambda *a, **kw: steps.append(time.time() - main._field_kibo_at)
        main.field_fight(timeout=9)
        assert steps and min(steps) >= KIBO_QUIET_FIGHT
        assert all(kind == 'hold' for kind, *_ in main.inputs)

    @pytest.mark.parametrize('x, y', [(60, 420), (1010, 340), (1130, 440)])
    def test_kibo_at_the_edge_and_between_the_buttons(self, clock, x, y):
        screen = no_kibo()
        screen[y - 22:y + 22, x - 45:x + 45] = frame('combat/team_s1_start')[312:356, 600:690]
        main = field(clock, screen)
        assert main.field_kibo_plates() == []
        main.field_fight(timeout=1, provoke=True)
        assert all(kind == 'hold' for kind, *_ in main.inputs)

    @pytest.mark.parametrize('own', [True, False])
    def test_enemy_of_the_task(self, clock, own):
        # The gate of a camp left out every plate, one of them surely of the camp
        main = field(clock, no_kibo())

        def plates():
            main._field_own = own
            return []

        main.field_kibo_plates = plates
        main.field_fight(timeout=2, provoke=True)
        kinds = [kind for kind, *_ in main.inputs]
        # Lock-on alone on the first look
        assert kinds[0] == 'tap' and ('attack' in kinds) == own

    @pytest.mark.parametrize('comes_at', [0, 1])
    def test_a_special_kibo_on_the_last_look(self, clock, comes_at):
        # It was not there while the names were read: before lock-on, and before the first attack
        main = field(clock, no_kibo())
        looks = []

        def plates():
            main._field_own = True
            return []

        main.field_kibo_plates = plates
        main.field_special_now = lambda: looks.append(1) or len(looks) > comes_at
        main.field_fight(timeout=3, provoke=True)
        kinds = [kind for kind, *_ in main.inputs]
        # Then nothing for KIBO_QUIET, but the lock is taken off
        assert looks and 'attack' not in kinds and (comes_at or 'tap' not in kinds)

    def test_every_look_before_a_boss_is_met(self, clock, monkeypatch):
        # The guard of a boss fight is off, not that of its start
        import tasks.combat.field as field_module
        from tasks.world.keywords import WorldBoss
        monkeypatch.setattr(field_module, 'boss_bar', lambda image: None)
        main = field(clock, frame('combat/team_s1_start'))
        main.field_fight(timeout=1, provoke=True, boss=WorldBoss.find('WorldBoss_1001004'))
        assert all(kind == 'hold' for kind, *_ in main.inputs)

    def test_provoke_not_next_to_kibo_without_icon(self, clock):
        # Its plate shows the level and no icon: a species never caught
        main = field(clock, frame('combat/team_s1_start'))
        main.field_fight(timeout=2, provoke=True)
        assert all(kind == 'hold' for kind, *_ in main.inputs)

    def test_no_provoke_by_default(self, clock):
        main = field(clock, frame('combat/team_s1_start'))
        main.field_fight(timeout=6)
        assert all(kind == 'hold' for kind, *_ in main.inputs)

    def test_provoke_not_next_to_kibo(self, clock):
        # A quest fight, but a kibo plate in sight: it may be a wild kibo, nothing is provoked
        main = field(clock, frame('kibo/plate_world_night'))
        main.field_fight(timeout=2, provoke=True)
        assert all(kind == 'hold' for kind, *_ in main.inputs)

    def test_provoke_not_near_special(self, clock):
        # A special kibo near: nothing at all
        main = field(clock, frame('combat/team_s1_start'), special=(310., -140.))
        assert main.field_fight(timeout=12, provoke=True) == 'avoid'
        assert all(kind == 'hold' for kind, *_ in main.inputs)


class TestMultiBarBossCatch:
    @pytest.fixture
    def fight(self, clock, monkeypatch):
        """
        Returns:
            callable: fight(bars, catch_hp, boss, **attrs) plays BossBar after BossBar, the last one stays. Gives back
                the result, the steps of the controller as (throttle, no_burst) per bar they came from, and the inputs
        """
        import tasks.combat.field as field_module
        from tasks.world.keywords import WorldBoss

        def run(bars, catch_hp=0.21, boss='WorldBoss_1011004', timeout=30, **attrs):
            boss = WorldBoss.find(boss)
            looks = iter(bars)
            state = {'bar': bars[0], 'look': -1}
            steps = []

            def next_frame():
                state['bar'] = next(looks, state['bar'])
                state['look'] += 1
                return frame('combat/field_elite')

            monkeypatch.setattr(field_module, 'boss_bar', lambda _: state['bar'])
            monkeypatch.setattr(field_module, 'boss_name_ocr', lambda _: boss.cn)
            main = field(clock, next_frame)
            main.is_hp_bar = lambda: True
            main.hp_ratio = lambda: 0.15
            main.field_switch = lambda *_a, **_kw: False
            main.field_retreat = lambda: pytest.fail('ran away')
            main.control_step = lambda _, throttle=False, no_burst=False: (
                steps.append((state['bar'], throttle, no_burst)) or 'attack')
            for name, value in attrs.items():
                setattr(main, name, value)
            return main.field_fight(timeout=timeout, boss=boss, catch_hp=catch_hp), steps, main.inputs
        return run

    def test_first_bar_of_two(self, fight):
        # 炎鬃霸主, 「4|7」: its first bar may go down to nothing, the catch HP is on the last one
        first = [BossBar(0.9, 2), BossBar(0.45, 2), BossBar(0.12, 2), BossBar(0., 2)]
        result, steps, _ = fight([*first, BossBar(0.99), BossBar(0.42), BossBar(0.19)])
        assert result == 'catch_ready'
        # Not throttled on the first bar, no burst at any time of a catch fight (live 12-21: ultimates finished
        # 森彩灵蝶 twice), throttled near the catch HP
        assert all(no_burst for *_, no_burst in steps)
        assert not any(throttle for bar, throttle, _ in steps if bar.lives == 2)
        assert steps[-1] == (BossBar(0.42), True, True)

    def test_boss_hp_never_rises_in_a_catch_fight(self, fight):
        # Live 12-21: after 15.5 % a frame read as an upper bar let ultimates go, the boss died
        result, steps, _ = fight([BossBar(0.4), BossBar(0.4), BossBar(0.2), BossBar(0.9, 2), BossBar(0.12)],
                                 catch_hp=0.15, boss='WorldBoss_1001004')
        assert result == 'catch_ready'
        assert steps and all(throttle and no_burst for _, throttle, no_burst in steps)

    def test_one_low_look_is_not_enough(self, fight):
        # An effect over the dots of the first bar: one look says 12 % of the last one
        result, steps, _ = fight([BossBar(0.12, 2)] * 3 + [BossBar(0.12)] + [BossBar(0.1, 2)] * 3
                                 + [BossBar(0.9)] * 2 + [BossBar(0.2)])
        assert result == 'catch_ready'
        assert BossBar(0.9) in [bar for bar, *_ in steps] and BossBar(0.12) not in [bar for bar, *_ in steps]

    @pytest.mark.parametrize('gone', [BossBar(None), BossBar(0.5, 0), None])
    def test_unread_is_not_hit(self, fight, gone):
        # A brush stroke over the bar for some looks: nothing is pressed until it is read again
        result, steps, _ = fight([BossBar(0.9)] * 3 + [gone] * 4 + [BossBar(0.5)] * 2 + [BossBar(0.2)],
                                 is_combo=lambda: True)
        assert result == 'catch_ready'
        assert {bar for bar, *_ in steps} == {BossBar(0.9), BossBar(0.5)}

    @pytest.mark.parametrize('gone', [BossBar(None), None])
    def test_unread_for_good(self, fight, gone):
        # Live 12-22: the last value read, 85.8 %, was taken for the HP while the bar fell to 2 %
        result, steps, inputs = fight([BossBar(0.858)] * 3 + [gone], is_combo=lambda: True, timeout=300)
        assert result == 'timeout'
        assert {bar for bar, *_ in steps} == {BossBar(0.858)}
        assert not [i for i in inputs if i[0] == 'attack']

    def test_unread_from_the_start(self, fight):
        result, steps, _ = fight([BossBar(None)])
        assert result == 'timeout' and not steps

    def test_unread_boss_to_beat(self, fight):
        # Nothing to catch: the fight goes on whatever its bar says
        _, steps, _ = fight([BossBar(None)], catch_hp=0., timeout=5)
        assert len(steps) > 3

    def test_field_fight_disables_hp_lock_burst_holding(self, clock, monkeypatch):
        """
        Open-world WorldBosses (`炎鬃霸主`) have no invulnerability HP-lock phases; `field_fight`
        must keep `_control_disable_hp_lock = True` while active so flat HP readings never suppress
        Ultimate / Kibo burst i-frames, and restore the flag on exit.
        """
        import tasks.combat.field as field_module

        monkeypatch.setattr(field_module, 'boss_bar', lambda _img: None)

        main = field(clock, lambda: frame('kibo/plate_world_night'))
        observed = []

        orig_loop = main.loop

        def spy_loop(**kw):
            for item in orig_loop(**kw):
                observed.append(main._control_update_hp_lock(0.422, True, 100.0))
                yield item

        main.loop = spy_loop
        res = main.field_fight(timeout=10, provoke=True)
        assert res == 'none'
        assert observed and all(v is False for v in observed)
        assert main._control_disable_hp_lock is False




def test_buttons_on_their_rings():
    # Each tap lands in the middle of the ring that is read for it
    from tasks.combat.controller import ULTIMATE_RING
    from tasks.combat.field import FIGHT_KIBO, FIGHT_ULTIMATE

    def middle(button):
        x1, y1, x2, y2 = button.button
        return (x1 + x2) // 2, (y1 + y2) // 2

    assert middle(FIGHT_ULTIMATE) == (902, 583) and ULTIMATE_RING[0] == (901, 583)
    assert middle(FIGHT_KIBO) == (970, 401) and KIBO_RING_CENTER == (970, 401)
