from alasio.testing.screenshot import image

from tasks.combat.controller import parse_clock, parse_wave
from tasks.combat.combat import Combat


class TestReaders:
    def test_clock(self):
        assert parse_clock('剩余 02:40') == 160
        assert parse_clock('剩余00:02') == 2
        assert parse_clock('剩余') is None

    def test_wave(self):
        assert parse_wave('击败敌人波次1/2') == (1, 2)
        assert parse_wave('击败敌人波次0/2') == (0, 2)
        assert parse_wave('挑战目标') is None

    @image('combat/abyss_v_ready.webp')
    def test_ready(self, main: Combat):
        # 塑流圜影V: the ultimate and the kibo special both full
        assert main.is_ultimate_ready()
        assert main.is_kibo_ready()

    @image('combat/abyss_v_cooling.webp')
    def test_cooling(self, main: Combat):
        # A moment later: both spent, the skill on cooldown (16)
        assert not main.is_ultimate_ready()
        assert not main.is_kibo_ready()

    @image('combat/abyss_v_wave2.webp')
    def test_hud_texts(self, main: Combat):
        # The second wave of V: 剩余 02:40, 击败敌人波次1/2, COMBO 4 / DAMAGE 159207
        main.control_reset_reads()
        assert main.control_clock() == 160
        assert main.control_wave() == (1, 2)
        assert main.control_damage() == 159207

    @image('combat/abyss_v_wave2.webp')
    def test_record_ocr_opt_in(self, main: Combat, monkeypatch):
        # HUD OCR is off by default so control_step() stays fast in both field and dungeon/abyss fights
        import tasks.combat.controller as controller_module
        from tasks.combat.controller import CombatController

        assert CombatController.control_record_ocr is False
        Inputs(main)
        ocr_calls = []
        orig_ocr = controller_module.Ocr
        orig_digit = controller_module.Digit

        class _SpyOcr:
            def __init__(self, area, name='', **kwargs):
                ocr_calls.append(name)
                cls = orig_digit if name == 'CombatDamage' else orig_ocr
                self._inner = cls(area, name=name, **kwargs)

            def ocr_single_line(self, image):
                return self._inner.ocr_single_line(image)

        monkeypatch.setattr(controller_module, 'Ocr', _SpyOcr)
        monkeypatch.setattr(controller_module, 'Digit', _SpyOcr)

        main.control_reset()
        for _ in range(4):
            main.control_step([])
        assert ocr_calls == []
        summary = main.control_summary()
        assert summary['clock_first'] is None and summary['clock_last'] is None
        main.control_end()

        # Opt-in diagnostic mode reads clock / wave / damage on the first step
        main.control_reset(record_ocr=True)
        main.control_step([])
        assert set(ocr_calls) == {'CombatClock', 'CombatWave', 'CombatDamage'}
        summary = main.control_summary()
        assert summary['clock_first'] == 160 and summary['clock_last'] == 160
        main.control_end()



class Inputs:
    """Inputs of the controller, recorded instead of sent"""

    def __init__(self, main):
        self.taps = []
        self.holds = []
        main.control_tap = lambda button: self.taps.append(button if isinstance(button, tuple) else str(button))
        main.control_hold = lambda: self.holds.append('hold')
        main.control_release = lambda: None
        main.joystick_hold = lambda dx, dy, duration=2.0: self.holds.append((dx, dy))
        main.device.screenshot_interval_set = lambda interval=None: None
        main.device.stuck_record_clear = lambda: None
        main._control_grab = lambda: None
        main.device.click_record_remove = lambda button: None
        main.field_switch = lambda hp: False


class TestControlStep:
    @image('combat/manual_approach.webp')
    def test_approach(self, main: Combat):
        # 银光闪闪 III, never won: 前往调查, nothing to fight yet, a walk of a second towards it
        inputs = Inputs(main)
        main.combat_manual_reset()
        main.combat_manual_step()
        assert inputs.holds and inputs.holds[0][0] == 0 and inputs.holds[0][1] < 0

    @image('combat/manual_wave.webp')
    def test_wave(self, main: Combat):
        # The wave of Lv.45 wolves: one input a look, the first ones the skill, the lock, then attacks
        inputs = Inputs(main)
        main.combat_manual_reset()
        from tasks.combat.enemy import enemy_bars
        actions = [main.control_step(enemy_bars(main.device.image)) for _ in range(4)]
        assert actions[0] in ('ultimate', 'kibo', 'skill')
        assert 'lockon' in actions
        assert actions[-1] in ('attack', 'skill', 'ultimate', 'kibo')
        assert ('1023', '530') not in inputs.taps

    @image('combat/abyss_v_ready.webp')
    def test_ultimate_ack(self, main: Combat, clock, monkeypatch):
        # Ultimate and kibo full: the ultimate first, then the kibo; the ultimate is not sent again while its ring
        # still looks full (waiting for the game to take it)
        monkeypatch.setattr('time.time', clock.perf_counter)
        inputs = Inputs(main)
        main.combat_manual_reset()
        assert main.control_step([]) == 'ultimate'
        clock.tick(0.25)
        assert main.control_step([]) == 'kibo'
        clock.tick(0.25)
        assert main.control_step([]) not in ('ultimate', 'kibo')
        assert [str(tap) for tap in inputs.taps[:2]] == ['FIGHT_ULTIMATE', 'FIGHT_KIBO']


class TestFrameGrabber:
    def test_frames(self):
        # Frames come in order, each one once, the capture runs while the last one is used
        import itertools
        import time as _time
        from tasks.combat.controller import FrameGrabber
        counter = itertools.count()

        def capture():
            _time.sleep(0.01)
            return next(counter)

        grabber = FrameGrabber(capture)
        grabber.start()
        try:
            frames = [grabber.next(timeout=2) for _ in range(5)]
        finally:
            grabber.stop()
        assert frames == sorted(frames) and len(set(frames)) == 5

    def test_error(self):
        from tasks.combat.controller import FrameGrabber

        def capture():
            raise ConnectionError('adb gone')

        grabber = FrameGrabber(capture)
        grabber.start()
        try:
            import pytest
            with pytest.raises(ConnectionError):
                grabber.next(timeout=2)
        finally:
            grabber.stop()

    @image('combat/hud_xiaoyu.webp')
    def test_cloud_web_grabber_paced(self, main: Combat):
        # On CloudWeb, FrameGrabber paces captures by CONTROL_INTERVAL instead of spinning PNG encodes
        from tasks.combat.controller import CONTROL_INTERVAL
        main.device.screenshot_interval_set = lambda interval=None: None
        main.device.is_cloud_web = True
        main.device.screenshot_method = lambda: main.device.image
        main._control_grab()
        try:
            assert main._control_grabber.interval == CONTROL_INTERVAL
        finally:
            main._control_ungrab()


class FakeGame:
    """
    A fight by hand on stubbed reads and a fake clock: who is on the field (slot badges), the skill icon of each member
    and its charges. A tap on a side portrait switches, a tap on the skill casts when a charge is there; charges come
    back one after the other.

        game = FakeGame(main, clock, monkeypatch, {1: 101010, 2: 109001, 3: 199001})
        actions = game.run(10)
    """

    def __init__(self, main, clock, monkeypatch, team, active=1, unknown=(), refuse_skill=False, ultimate=False,
                 charge_on=0., charge_off=0.):
        import time as _time
        from tasks.combat import controller
        from tasks.combat.profile import character_profile
        self.main, self.clock = main, clock
        self.team = dict(team)
        self.active = active
        self.unknown = set(unknown)
        self.refuse_skill = refuse_skill
        profiles = {slot: character_profile(hero) for slot, hero in team.items()}
        self.cd = {slot: p.skill_cd for slot, p in profiles.items()}
        self.most = {slot: p.skill_charges for slot, p in profiles.items()}
        self.charges = dict(self.most)
        self.recharge = {slot: None for slot in team}
        self.taps = []
        self.casts = []
        self.ultimates = []
        # Switches away from a member whose ultimate was full
        self.left_full = 0
        self.fielded = [active]
        # The ultimate energy of each member, 0 to 1: full or not at the start, charged on the field and off it, a tap
        # on a full ring drains it
        self.energy = {slot: 1. if ultimate else 0. for slot in team}
        self.charge_on = charge_on
        self.charge_off = charge_off
        monkeypatch.setattr(_time, 'time', clock.perf_counter)
        monkeypatch.setattr(controller, 'skill_icons', lambda: self)
        main.team_side_slots = self.sides
        main.team_active_slot = lambda sides=None: self.active
        main.team_side_hp = lambda: [1., 1.]
        main.control_tap = self.tap
        main.field_tap = self.tap
        main.control_release = lambda: None
        main.control_hold = lambda: self.taps.append('HOLD')
        main.control_clock = main.control_wave = main.control_damage = lambda: None
        main.hp_ratio = lambda: 1.
        main.is_hp_bar = lambda: True
        main.is_combo = lambda: True
        main.is_ultimate_ready = lambda: self.energy[self.active] >= 1.
        main.control_ultimate_fill = lambda: self.energy[self.active]
        main.is_kibo_ready = lambda: False
        main.device.stuck_record_clear = lambda: None
        main._control_grab = lambda: None
        main._control_open_log = lambda: None
        main.control_reset()

    def sides(self):
        return [s for s in sorted(self.team) if s != self.active]

    def identify(self, image, candidates=None):
        if self.active in self.unknown:
            return None, 0.2
        return self.team[self.active], 0.8

    def charge(self, slot):
        while self.recharge[slot] is not None and self.clock.now >= self.recharge[slot]:
            self.charges[slot] += 1
            self.recharge[slot] = self.recharge[slot] + self.cd[slot] if self.charges[slot] < self.most[slot] else None
        return self.charges[slot]

    def match(self, image, heroes):
        on = None if self.active in self.unknown else self.team[self.active]
        charges = self.charge(self.active)
        # All charges: the ready icon; a charge left: the time to the next one over it; none: dark
        lit = 0.8 if charges == self.most[self.active] else 0.75 if charges else 0.1
        return {hero: (0.8, lit) if hero == on else (0.3, 0.2) for hero in heroes}

    def tap(self, button):
        name = button if isinstance(button, tuple) else str(button)
        self.taps.append(name)
        if name in ('TEAM_SIDE_TOP', 'TEAM_SIDE_BOTTOM'):
            if self.energy[self.active] >= 1.:
                self.left_full += 1
            self.active = self.sides()[0 if name == 'TEAM_SIDE_TOP' else 1]
            self.fielded.append(self.active)
        elif name == 'FIGHT_ULTIMATE' and self.energy[self.active] >= 1.:
            self.energy[self.active] = 0.
            self.ultimates.append((round(self.clock.now, 2), self.active))
        elif name == 'FIGHT_SKILL' and not self.refuse_skill and self.charge(self.active):
            if self.charges[self.active] == self.most[self.active]:
                self.recharge[self.active] = self.clock.now + self.cd[self.active]
            self.charges[self.active] -= 1
            self.casts.append((round(self.clock.now, 2), self.active))

    def run(self, seconds, step=0.25):
        actions = []
        end = self.clock.now + seconds
        while self.clock.now < end:
            self.clock.tick(step)
            for slot in self.energy:
                rate = self.charge_on if slot == self.active else self.charge_off
                self.energy[slot] = min(1., self.energy[slot] + rate * step)
            actions.append(self.main.control_step([]))
        return actions


TRIO = {1: 101010, 2: 109001, 3: 199001}


class TestKits:
    @image('combat/hud_xiaoyu.webp')
    def test_scout_then_support_leaves(self, main: Combat, clock, monkeypatch):
        # 涂山小玉, 末音, the avatar: each slot comes once, is identified and casts its skill; the avatar (a support)
        # leaves for the main damage dealer once its skill is taken
        game = FakeGame(main, clock, monkeypatch, TRIO)
        game.run(16)
        assert game.fielded[:4] == [1, 2, 3, 1]
        # 末音 spends both her charges before she leaves
        assert [slot for _, slot in game.casts][:4] == [1, 2, 2, 3]
        summary = main.control_summary()
        assert summary['team'] == {1: '涂山小玉', 2: '末音', 3: '星临者'} and not summary['generic']

    @image('combat/hud_xiaoyu.webp')
    def test_dealer_visit_and_support_due(self, main: Combat, clock, monkeypatch):
        # The main dealer cooling down: 末音 visits when her skill is ready and goes back after it; the avatar comes
        # again when the 24 s of its buff ran out
        game = FakeGame(main, clock, monkeypatch, TRIO)
        game.run(60)
        fielded = game.fielded
        assert fielded[:4] == [1, 2, 3, 1]
        # After the scouting, every visit ends on the main dealer
        assert all(slot == 1 for slot in fielded[3::2])
        assert fielded.count(2) >= 3 and fielded.count(3) >= 2
        # The main dealer casts its skill as soon as it is ready again (涂山小玉 16 s): 1 s, 17 s, 33 s, 49 s
        main_casts = [t for t, slot in game.casts if slot == 1]
        assert len(main_casts) == 4
        assert all(15.5 <= b - a <= 17 for a, b in zip(main_casts, main_casts[1:]))

    @image('combat/hud_xiaoyu.webp')
    def test_buff_of_the_ultimate_visits(self, main: Combat, clock, monkeypatch):
        # 源千代, 兰香子, the avatar: 兰香子 gives the team her 24 s with the ultimate, comes for it and leaves again;
        # 源千代 keeps the field most of the fight
        game = FakeGame(main, clock, monkeypatch, {1: 104001, 2: 101014, 3: 199001}, charge_on=0.04, charge_off=0.04)
        on_field = {1: 0, 2: 0, 3: 0}
        for _ in range(240):
            game.run(0.25)
            on_field[game.active] += 1
        assert on_field[1] > 0.6 * 240, on_field
        assert game.fielded.count(2) >= 2
        assert any(slot == 2 for _, slot in game.ultimates)
        assert game.left_full == 0

    @image('combat/hud_xiaoyu.webp')
    def test_member_rotation(self, main: Combat, clock, monkeypatch):
        # 源千代 by tasks/combat/rotations/104001.yaml: a heavy attack held right after her skill, her chain, never a
        # switch between the two
        game = FakeGame(main, clock, monkeypatch, {1: 104001, 2: 101014, 3: 199001})
        actions = []
        for _ in range(200):
            actions += [(game.active, action) for action in game.run(0.25)]
        assert main.control_summary()['member_rotations'] == ['源千代 业火']
        hers = [action for slot, action in actions if slot == 1]
        casts = [i for i, action in enumerate(hers[:-12]) if action == 'skill']
        assert len(casts) >= 3
        for i in casts:
            follow = hers[i + 1:i + 12]
            assert 'heavy' in follow[:3] or 'hold' in follow[:3], follow
            first = next(k for k, action in enumerate(follow) if action in ('heavy', 'hold'))
            assert 'switch' not in follow[:first]
        # The others keep the order of the controller
        assert not [a for slot, a in actions if slot != 1 and a in ('heavy', 'hold')]

    @image('combat/hud_xiaoyu.webp')
    def test_member_rotation_off(self, main: Combat, clock, monkeypatch):
        main.control_member_rotations = False
        game = FakeGame(main, clock, monkeypatch, {1: 104001, 2: 101014, 3: 199001})
        assert 'HOLD' not in game.run(30) and 'HOLD' not in game.taps

    @image('combat/hud_xiaoyu.webp')
    def test_a_team_of_supports_has_a_dealer(self, main: Combat, clock, monkeypatch):
        # 兰香子 209 %, the avatar 202 %, 莉莉 245 %: all give buffs, 莉莉 keeps the field
        game = FakeGame(main, clock, monkeypatch, {1: 101014, 2: 199001, 3: 102001})
        game.run(60)
        assert [s for s, m in main._control_members.items() if m.dealer] == [3]
        assert all(slot == 3 for slot in game.fielded[4::2]) or game.fielded.count(3) >= 3
        assert main._control_main_slot(clock.now) == 3

    @image('combat/hud_xiaoyu.webp')
    def test_unknown_member_generic(self, main: Combat, clock, monkeypatch):
        # Slot 2 not identified: logged, the generic rotation for the whole fight
        game = FakeGame(main, clock, monkeypatch, TRIO, unknown=(2,))
        game.run(12)
        assert main._control_generic
        assert main.control_summary()['generic']

    @image('combat/hud_xiaoyu.webp')
    def test_skill_not_taken(self, main: Combat, clock, monkeypatch):
        # A skill tap the game does not take: tried again, rest after two misses instead of a tap a look
        game = FakeGame(main, clock, monkeypatch, {1: 101010}, refuse_skill=True)
        actions = game.run(8)
        taps = actions.count('skill')
        assert 2 <= taps <= 4
        assert main.control_summary()['fails'].get('skill', 0) >= 2

    @image('combat/hud_xiaoyu.webp')
    def test_state_hold(self, main: Combat, clock, monkeypatch):
        # 涂山小玉's ultimate gives her 「与君结缘」 for 10 s, during which holding attack makes her empowered attacks:
        # attack held until shortly before the state ends, then taps again
        main.control_state_hold = True
        FakeGame(main, clock, monkeypatch, {1: 101010}, ultimate=True)
        start = clock.now
        timeline = []
        while clock.now - start < 14:
            clock.tick(0.25)
            timeline.append((clock.now - start, main.control_step([])))
        ultimate = next(t for t, action in timeline if action == 'ultimate')
        holds = [t for t, action in timeline if action == 'hold']
        # The ultimate on the first look, before she is identified (about a second): held from then on
        assert holds and holds[0] - ultimate <= 1.25
        # Held through the state, except the looks of other inputs (her skill and its held heavy attack)
        assert max(holds) < ultimate + 10.25
        assert sum(1 for t in holds if t < ultimate + 9) >= 25
        assert all(action != 'hold' for t, action in timeline if t > ultimate + 10.5)

    @image('combat/hud_xiaoyu.webp')
    def test_skill_hold(self, main: Combat, clock, monkeypatch):
        # Her skill: attack held right after it derives a special heavy attack (星鸣技后长按攻击键，可派生特殊重击)
        main.control_state_hold = True
        game = FakeGame(main, clock, monkeypatch, {1: 101010})
        actions = game.run(4)
        skill = actions.index('skill')
        assert actions[skill + 1:skill + 4] == ['hold'] * 3
        assert 'hold' not in actions[skill + 7:]

    @image('combat/hud_xiaoyu.webp')
    def test_main_by_elements(self, main: Combat, clock, monkeypatch):
        # 塑流圜影VII: wood and ice enemies, wind -25 % and +25 %, lightning 0 and -25 %: 涂山小玉 stays the main one
        main.combat_enemy_elements = lambda: (4, 5)
        game = FakeGame(main, clock, monkeypatch, TRIO)
        game.run(40)
        assert game.fielded[:4] == [1, 2, 3, 1]

    @image('combat/hud_xiaoyu.webp')
    def test_main_by_element(self, main: Combat, clock, monkeypatch):
        # Wood alone: wind -25 %, lightning neutral, so 末音 keeps the field and 涂山小玉 visits
        main.combat_enemy_elements = lambda: (4,)
        game = FakeGame(main, clock, monkeypatch, TRIO)
        game.run(40)
        fielded = game.fielded
        assert fielded[:4] == [1, 2, 3, 2]
        assert all(slot == 2 for slot in fielded[3::2])

    @image('combat/hud_xiaoyu.webp')
    def test_taps_by_default(self, main: Combat, clock, monkeypatch):
        # Measured 12-04: taps beat the held attacks of 与君结缘, so no hold unless asked
        game = FakeGame(main, clock, monkeypatch, {1: 101010}, ultimate=True)
        actions = game.run(12)
        assert 'ultimate' in actions and 'hold' not in actions

    @image('combat/hud_xiaoyu.webp')
    def test_bench_ultimate(self, main: Combat, clock, monkeypatch):
        # Off the field the members charge their ultimate (3.8 %/s measured): once one is full for a while it comes in
        # for it, casts it before it leaves, and the main dealer comes back
        game = FakeGame(main, clock, monkeypatch, TRIO, charge_on=0.02, charge_off=0.038)
        game.run(90)
        by_slot = {slot: [t for t, s in game.ultimates if s == slot] for slot in TRIO}
        # Every member cast its ultimate more than once, the bench ones within ~30 s of each other
        assert all(len(times) >= 2 for times in by_slot.values()), by_slot
        for slot in (2, 3):
            times = by_slot[slot]
            assert all(b - a < 40 for a, b in zip(times, times[1:])), (slot, times)
        # Nobody left the field with a full ring: after each departure the energy of the one leaving was not full
        assert game.left_full == 0

    @image('combat/hud_xiaoyu.webp')
    def test_team_kept_between_field_fights(self, main: Combat, clock, monkeypatch):
        # Field fights of one task keep the team learned in the first one: no visits of each slot again
        game = FakeGame(main, clock, monkeypatch, TRIO)
        game.run(12)
        assert main._control_resolved
        members = dict(main._control_members)
        main.control_reset(keep_team=True)
        assert main._control_resolved and main._control_members == members
        assert main._control_slot is None
        # A fight of a new task starts from nothing
        main.control_reset()
        assert not main._control_resolved and not main._control_members

    @image('combat/hud_xiaoyu.webp')
    def test_keep_team_resets_lock_generic_and_pauses_bench_charge(self, main: Combat, clock, monkeypatch):
        game = FakeGame(main, clock, monkeypatch, TRIO)
        game.run(12)
        main._manual_locked = True
        main._control_generic = True
        main._control_seen[2] = 10.
        main.control_end()
        # Walking 120 s between elites must not count as in-combat bench ultimate charging
        clock.tick(120)
        main.control_reset(keep_team=True)
        assert not main._manual_locked
        assert not main._control_generic
        assert main._control_seen == {}
        now = clock.perf_counter()
        assert all(m.bench_full(now) < 0 for m in main._control_members.values())

    @image('combat/hud_xiaoyu.webp')
    def test_main_dealer_reclaims_field_between_20_and_45_percent_hp(self, main: Combat, clock, monkeypatch):
        game = FakeGame(main, clock, monkeypatch, TRIO)
        game.run(12)
        assert main._control_resolved
        now = clock.perf_counter()
        # Sub-DPS 末音 (slot 2) visited and spent her skill while main DPS 涂山小玉 (slot 1) sits at 36% HP (<45%):
        # control_plan must still return slot 1 so sub-DPS/support never camps on field for 60s.
        main._control_slot = 2
        main._control_sides = [1, 3]
        main._control_arrived = now - 7.0
        monkeypatch.setattr(main, 'team_side_hp', lambda: [0.36, 0.80])
        assert main.control_plan(main._control_members[2], now, ultimate=False) == 1
        # Support 星临者 (slot 3) after Support_MAX also returns slot 1 at 36% HP
        main._control_slot = 3
        main._control_sides = [1, 2]
        main._control_arrived = now - 6.0
        monkeypatch.setattr(main, 'team_side_hp', lambda: [0.36, 0.28])
        assert main.control_plan(main._control_members[3], now, ultimate=False) == 1

