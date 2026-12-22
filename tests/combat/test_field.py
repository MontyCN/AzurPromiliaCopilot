import os
import time

import pytest

from alasio.base.image.imfile import image_load
from alasio.testing.screenshot import image

from module.config.config import Config

from tasks.combat.field import KIBO_AWAY_TRIES, KIBO_RING_CENTER, KIBO_RING_RADIUS, FieldCombat, ring_fill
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
        # 日渡尘影 IV before its fight: kibo enemies carry plates until they fight (dungeon fights have no guard)
        assert len(main.field_kibo_plates()) == 2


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



class TestProvoke:
    def test_provoke_quest_enemy(self, clock):
        # A quest fight: enemies stand here and nothing fights yet, no kibo plate: lock on and attack to start it
        main = field(clock, frame('combat/team_s1_start'))
        main.field_fight(timeout=6, provoke=True)
        assert ('tap', 'FIGHT_LOCKON') in main.inputs
        assert any(kind == 'attack' for kind, *_ in main.inputs)

    def test_no_provoke_by_default(self, clock):
        main = field(clock, frame('combat/team_s1_start'))
        main.field_fight(timeout=6)
        assert all(kind == 'hold' for kind, *_ in main.inputs)

    def test_provoke_not_next_to_kibo(self, clock):
        # A quest fight, but a kibo plate in sight: it may be a wild kibo, nothing is provoked
        main = field(clock, frame('kibo/plate_world_night'))
        main.field_fight(timeout=12, provoke=True)
        assert all(kind == 'hold' for kind, *_ in main.inputs)

    def test_provoke_not_near_special(self, clock):
        # A special kibo near: nothing at all
        main = field(clock, frame('combat/team_s1_start'), special=(310., -140.))
        assert main.field_fight(timeout=12, provoke=True) == 'avoid'
        assert all(kind == 'hold' for kind, *_ in main.inputs)


class TestMultiBarBossCatch:
    def test_multibar_upper_layer_never_crashes_or_leashes_and_stops_on_final_bar(self, clock, monkeypatch):
        """
        Regression for 4-bar WorldBoss (`炎鬃霸主`, `hpIndex="4|7"`, `catch_hp=0.21`):
        - Upper non-red layers (`boss_hp_ratio=None`, `boss_active_layer_ratio=0.90 -> 0.12`) must NOT raise
          `TypeError`, must NOT throttle/suppress bursts prematurely, and must NOT run out of the arena on `hp=0.15`.
        - Once the final red bar appears (`boss_hp_ratio=0.42 -> 0.19`), `throttle` and `no_burst` engage and
          `field_fight` returns `'catch_ready'` cleanly at `0.19 <= 0.21`.
        """
        import tasks.combat.field as field_module
        from tasks.world.keywords import WorldBoss

        boss = WorldBoss.find('WorldBoss_1011004')
        seq = iter([
            (None, 0.90),
            (None, 0.45),
            (None, 0.12),
            (0.42, None),
            (0.19, None),
        ])
        state = {'cur': (None, 0.90)}
        step_flags = []

        def next_frame():
            state['cur'] = next(seq, (0.19, None))
            return frame('combat/field_elite')

        monkeypatch.setattr(field_module, 'boss_hp_ratio', lambda _img: state['cur'][0])
        monkeypatch.setattr(field_module, 'boss_active_layer_ratio', lambda _img: state['cur'][1])
        monkeypatch.setattr(field_module, 'boss_name_ocr', lambda _img: '炎鬃霸主')

        main = field(clock, next_frame)
        main.is_hp_bar = lambda: True
        main.hp_ratio = lambda: 0.15
        main.field_switch = lambda *_a, **_kw: False
        retreats = []
        main.field_retreat = lambda: retreats.append(True)
        main.control_step = lambda _bars, throttle=False, no_burst=False: (
            step_flags.append((throttle, no_burst)) or 'attack'
        )

        res = main.field_fight(timeout=30, boss=boss, catch_hp=0.21)
        assert res == 'catch_ready'
        assert retreats == []
        # Upper layer frames (even at 0.12 of Bar 4) are not throttled, but no burst at any time of a catch fight
        # (live 12-21: upper bars read as 100 % let ultimates finish 森彩灵蝶 twice); the final red bar at 0.42
        # engages `throttle=True`.
        assert (False, True) in step_flags
        assert all(no_burst for _, no_burst in step_flags)
        assert step_flags[-1] == (True, True)

    def test_boss_hp_never_rises_in_a_catch_fight(self, clock, monkeypatch):
        # Live 12-21: after 15.5 % a frame read the upper-bar logic as 100 %, ultimates went off, the boss died
        import tasks.combat.field as field_module
        from tasks.world.keywords import WorldBoss

        boss = WorldBoss.find('WorldBoss_1001004')
        seq = iter([(0.40, None), (0.20, None), (None, 0.9), (1.0, None), (0.12, None)])
        state = {'cur': (0.40, None)}
        step_flags = []

        def next_frame():
            state['cur'] = next(seq, (0.12, None))
            return frame('combat/field_elite')

        monkeypatch.setattr(field_module, 'boss_hp_ratio', lambda _img: state['cur'][0])
        monkeypatch.setattr(field_module, 'boss_active_layer_ratio', lambda _img: state['cur'][1])
        monkeypatch.setattr(field_module, 'boss_name_ocr', lambda _img: '森彩灵蝶')
        main = field(clock, next_frame)
        main.is_hp_bar = lambda: True
        main.hp_ratio = lambda: 0.9
        main.field_switch = lambda *_a, **_kw: False
        main.field_retreat = lambda: None
        main.control_step = lambda _bars, throttle=False, no_burst=False: (
            step_flags.append((throttle, no_burst)) or 'attack'
        )
        assert main.field_fight(timeout=30, boss=boss, catch_hp=0.15) == 'catch_ready'
        # Every step after the 20 % reading stays throttled, the misreads included
        assert step_flags and all(flags == (True, True) for flags in step_flags)

    def test_field_fight_disables_hp_lock_burst_holding(self, clock, monkeypatch):
        """
        Open-world WorldBosses (`炎鬃霸主`) have no invulnerability HP-lock phases; `field_fight`
        must keep `_control_disable_hp_lock = True` while active so flat HP readings never suppress
        Ultimate / Kibo burst i-frames, and restore the flag on exit.
        """
        import tasks.combat.field as field_module

        monkeypatch.setattr(field_module, 'boss_hp_ratio', lambda _img: None)
        monkeypatch.setattr(field_module, 'boss_active_layer_ratio', lambda _img: None)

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
