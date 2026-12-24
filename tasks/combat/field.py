import math
import time

from alasio.base.timer import Timer
from alasio.logger import logger

from module.base.button import ClickButton
from tasks.combat.boss_catch import (
    STAGE2_MARGIN,
    boss_bar,
    boss_name_is_special,
    boss_name_says_special,
    boss_name_ocr,
    mask_and_save_boss_screenshot,
)
from tasks.combat.controller import CombatController
from tasks.combat.enemy import enemy_bars
from tasks.combat.state import JOYSTICK_RADIUS, WALK_SPIRAL, CombatState
from tasks.combat.team import SIDE_PORTRAITS, CombatTeam
from tasks.kibo.plate import guard_levels, guard_plates
from tasks.kibo.shiny import PROOF_ORDINARY, enemy_proof, unproven_strict
from tasks.map.control.lockon import FIGHT_LOCKON, is_lockon_active, lock_star
from tasks.stroll.census import special_kibo_near

# The skill cluster, the same on the world HUD and the dungeon HUD
FIGHT_ATTACK = (1023, 530)
FIGHT_SKILL = ClickButton((885, 456, 909, 480), name='FIGHT_SKILL')
# The character's ultimate (星决技) is the round button left of the attack, the kibo's skill the one above the skill
# (CN and JP alike; a team in a stage without kibo, 训练 lessons, has no button up there). Read from the icons (the
# ultimate carries the character's own glyph, the kibo button the kibo's) and live 12-18: a tap at the lower one gave
# 源千代's 星决技 cut-in, taps at the upper one are the kibo casts the codex counts
FIGHT_ULTIMATE = ClickButton((890, 571, 914, 595), name='FIGHT_ULTIMATE')
FIGHT_KIBO = ClickButton((958, 389, 982, 413), name='FIGHT_KIBO')
# Evade / dash boot button directly below attack (center ~1026, 662; matches DASH_BUTTON in joystick.py)
FIGHT_EVADE = ClickButton((1010, 646, 1042, 678), name='FIGHT_EVADE')
# Counter / parry shield button directly right of attack (center ~1160, 526; 反制)
FIGHT_COUNTER = ClickButton((1144, 510, 1176, 542), name='FIGHT_COUNTER')
# The ring around the kibo skill fills up while it charges (hits charge it; full on entering a daily stage)
KIBO_RING_CENTER = (970, 401)
KIBO_RING_RADIUS = 36
# Seconds between two taps of the character skill and the ultimate, a tap on cooldown does nothing
SKILL_INTERVAL = 4
ULTIMATE_INTERVAL = 6
# Seconds a member fights before the next one comes in, members entering the field use their tag-in skill
SWITCH_INTERVAL = 25

# Nothing left on screen this long after fighting: the fight is over
FIELD_END = 5
# Seconds to wait at the start for something to fight before looking around
FIELD_ENGAGE = 8
# The same after field_look_on(): a look, lock-on, and the attacks of two looks
FIELD_ENGAGE_LOOK = 7
# The owner's rule for every fight in the open world: a 异色 / 星彩 / 闪光 kibo, a 珍迹 kibo, any kibo with a marker
# of its own (特殊奇波) is never attacked ("这种你绝对不能打他"). So nothing starts a fight here: attacks only answer
# enemies that fight (an HP bar, the COMBO counter, native auto battle), and a kibo name plate around the character
# during a fight (a creature that is not fighting: a wild kibo, a special one among them) is run away from before
# anything is pressed. Near a special kibo nothing is pressed at all, skills and ultimates reach it too.
# Plates are looked for around the character; the skill cluster and the side portraits carry round icons like theirs
KIBO_GUARD_AREA = (150, 60, 1100, 600)
KIBO_GUARD_HUD = (800, 290, 1280, 720)
KIBO_GUARD_MINIMAP = (0, 0, 245, 205)
KIBO_PLATE_PERSIST_PX = 160
# Before a fight is started (field_fight(provoke=True)) the 「Lv.」 of a plate is looked for all over the screen,
# between the buttons too: lock-on takes a kibo from there as well
KIBO_START_AREA = (0, 20, 1280, 680)
# Seconds after a kibo plate was seen in which no fight is started, longer than field_fight() looks for one: a kibo that
# is out of the picture on one look is still there (live 12-23: 5 looks with 木兜兜, one without, 3 attack presses)
KIBO_QUIET = 20.
# Seconds from a lock-on until the view stands, as after a drag (camera_drag.TURN_SECONDS)
LOCK_SECONDS = 1.2
# The same in a fight that only the COMBO counter or native auto battle shows, no HP bar: nothing is pressed
KIBO_QUIET_FIGHT = 5.
# A run away from a kibo, seconds; after this many runs the fight is left to it ('avoid')
KIBO_AWAY_RUN = 2.5
KIBO_AWAY_TRIES = 3
# A special kibo the big-map scans saw (tasks/stroll/census.py) is near within this many metres, and still counts this
# long after it was last seen: 异色 sightings last a day (their letters go after 86400 s), a 珍迹 kibo stays until the
# Monday / Thursday refresh
SPECIAL_KIBO_METRES = 40.
SPECIAL_KIBO_AGE = 86400
SPECIAL_KIBO_REFRESH = 1.5
# Leave the fight below this HP of the member on the field, running back this many seconds: out of the
# battle field of a field elite (20 m, world_enemy_group battleRadius), which ends its fight
FIELD_RETREAT_HP = 0.2
FIELD_RETREAT_RUN = 5
# Leaving a fight before a menu: seconds without a sign of it that end it, seconds of fighting back first, and the
# headings of the runs (joystick dx, dy: +dy is back, away from what the camera looks at)
FIELD_LEAVE_CLEAR = 3
FIELD_LEAVE_FIGHT = 90
FIELD_LEAVE_HEADINGS = ((0, 1), (0, 1), (0.7, 0.7), (0.7, 0.7), (-0.7, 0.7), (-0.7, 0.7))
# Switch to another member below this HP
FIELD_SWITCH_HP = 0.45
# Bars of elites and bosses sit at the top of the screen (y 47), the floating bars of mobs below it; a floating bar
# this thin belongs to an enemy far away (2-3 px far, 6 and more close by)
ENEMY_TOP_BAR_Y = 80
FAR_BAR_HEIGHT = 3
# Weakening a boss to catch it: a reading may be this much above the lowest one before (hit flash, the tick of the
# catch threshold), more is a misread
BOSS_HP_NOISE = 0.05
# Seconds a boss to catch is left alone while its HP is not readable, then the fight is given up. An effect over the bar
# is gone after one or two looks
BOSS_UNREAD_SECONDS = 10
# Re-check top boss name OCR every N seconds while a boss HP bar is active (plus frames 1-2)
BOSS_NAME_OCR_INTERVAL = 1.5
# What a second look confirms (a bar, the name of a boss, its HP to catch) is at least this many seconds old: an effect
# lasts longer than a quick look
FIELD_CONFIRM = 0.6


def ring_fill(image, center, radius, threshold=190):
    """
    Returns:
        float: Part of the ring that is lit, 0 to 1
    """
    cx, cy = center
    hits = 0
    for k in range(48):
        theta = 2 * math.pi * k / 48
        lit = False
        for r in (radius - 1, radius, radius + 1):
            x = int(round(cx + r * math.cos(theta)))
            y = int(round(cy + r * math.sin(theta)))
            if image[y, x].min() > threshold:
                lit = True
                break
        hits += lit
    return hits / 48


# Results of field_fight() after which nothing may be cast here either: a kibo that must not be hit is still near
FIELD_REFUSED = frozenset({'unproven', 'avoid', 'shiny', 'shiny_starlink'})


class FieldCombat(CombatState, CombatTeam, CombatController):
    """
    Fights in the open world.

    Native auto battle stays on in the field: the world HUD shows 待机中 while nothing is in its reach
    and 自动战斗中 while it fights. It does not start a fight with a creature that does not attack,
    and any input (joystick, a tap on the cluster) hands the control to the player for a while
    (the banner is gone ~30 s). So the fight is mixed: native auto battle fights when it does,
    otherwise the enemies on screen are fought by hand by the controller of the commissions
    (tasks/combat/controller.py: a look every ~0.25 s, the kits of the team, the team kept from one fight of a
    task to the next), a walk toward a far enemy in between.

    Kibo guard (the owner's rule, KIBO_GUARD_AREA): nothing is attacked that does not fight, a kibo name plate
    next to a fight is run away from before any input, nothing at all is pressed near a special kibo.

    Tasks bring the character next to the enemies (World.world_goto, a route) and call field_fight().
    """
    _field_switch = None
    _field_skill = None
    _field_ultimate = None
    # Which side portrait the next turn of the rotation takes
    _field_rotation = 0
    # field_kibo_plates() looks in KIBO_START_AREA too
    _field_starting = False
    # If a plate on the last look is surely that of an enemy of the task (PlateGate.own)
    _field_own = False
    # When a kibo was last seen by field_fight()
    _field_kibo_at = 0.
    # The same for a special kibo alone
    _field_special_at = 0.
    # If the first look after a lock-on is still to come
    _field_lock_new = False
    # If the lock-on button looked active before field_start() tapped it: sandy ground does too
    _field_gold = False
    # If the lock is one of before field_start(): the view did not turn to what is locked
    _field_lock_kept = False
    # If nothing comes of waiting any longer in this place: nothing is locked on, or a kibo that was not read is near
    _field_idle = False
    # Turns and walks to what was seen, by field_look_on(), before a fight that is to be started is given up. 0: the
    # walk around of WALK_SPIRAL
    FIELD_LOOKS = 0

    def field_timers_reset(self):
        """
        Timers of a fight by hand: the next member, the skill, the ultimate
        """
        self._field_switch = Timer(SWITCH_INTERVAL).start()
        self._field_skill = Timer(SKILL_INTERVAL)
        self._field_ultimate = Timer(ULTIMATE_INTERVAL)

    def field_attack(self, taps=3):
        """
        A burst of normal attacks, one touch per tap
        """
        x, y = FIGHT_ATTACK
        builder = self.device.touch
        for _ in range(taps):
            builder.down(x, y).commit().wait(40)
            builder.up().commit().wait(180)
        builder.send()
        self.device.stuck_record_clear()

    def field_tap(self, button):
        """
        A tap that may repeat for a whole fight, out of the record of repeated clicks
        """
        self.device.click(button)
        self.device.click_record_remove(button)

    def is_field_locked_on(self, image=None):
        """
        Returns:
            bool: If lock-on is on
        """
        return is_lockon_active(getattr(self.device, 'image', None) if image is None else image)

    """
    Kibo guard
    """

    def _notify_shiny_boss(self, boss_name, shot='', shiny_action='abort'):
        """Send a deduplicated OnePush alert when a 异色/特殊 boss or elite is detected."""
        from module.notify import notify_shiny
        from tasks.map.keywords import MapPlane
        mm = getattr(self, 'minimap', None)
        plane_id = getattr(mm, 'plane', 0) if mm is not None else 0
        plane_obj = MapPlane.find(plane_id) if plane_id else None
        return notify_shiny(
            getattr(self, 'config', None),
            label=f'异色/特殊头目 {boss_name}',
            plane=plane_obj.cn if plane_obj is not None else '',
            position=getattr(mm, 'position', None) if mm is not None else None,
            action=(
                '已零攻击切入星结模式'
                if shiny_action == 'starlink_only'
                else '已零攻击立刻撤退保护，等待你上线收服'
            ),
            screenshot=shot,
        )

    def field_kibo_plates(self):
        """
        Returns:
            list[KiboPlate]: Kibo name plates around the character on this screenshot (tasks/kibo/plate.py), with or
                without the icon a species gets with its first catch. A creature that is not fighting: the plate of a
                kibo enemy gives way to its HP bar once it fights
        """
        x1, y1, x2, y2 = KIBO_GUARD_HUD
        mx1, my1, mx2, my2 = KIBO_GUARD_MINIMAP
        plates = [
            plate
            for plate in guard_plates(self.device.image, area=KIBO_GUARD_AREA)
            if not (x1 <= plate.icon[0] <= x2 and y1 <= plate.icon[1] <= y2)
            and not (mx1 <= plate.icon[0] <= mx2 and my1 <= plate.icon[1] <= my2)
        ]
        if self._field_starting:
            plates += guard_levels(self.device.image, area=KIBO_START_AREA, known=plates)
        self._field_own = False
        return plates

    def field_start(self, plates, locked):
        """
        One look of starting a fight with enemies that stand still, the one place where something is attacked that does
        not fight yet. Lock-on comes first and is no attack. The attacks follow on a later look, only at what its plate
        says is an enemy of this task (PlateGate): an enemy with an HP bar is fought by field_fight() itself, and
        whatever has neither may be a kibo.

        Args:
            plates (list[KiboPlate]): field_kibo_plates()
            locked (bool): If lock-on was tapped

        Returns:
            bool: If lock-on is tapped now
        """
        if locked and self._field_lock_new:
            self._field_lock_new = False
            self.field_locked_look()
        if plates or time.time() - self._field_kibo_at < KIBO_QUIET:
            self._field_idle = True
            if locked:
                logger.info(f'A kibo is near {plates}, no fight is started')
                if not self._field_gold and self.is_field_locked_on():
                    self.field_tap(FIGHT_LOCKON)
            return False
        if (not locked or self._field_own) and self.field_special_now():
            self._field_kibo_at = self._field_special_at = time.time()
            return False
        if not locked and self.field_lock_face():
            return False
        if not locked:
            self._field_lock_new = True
            self._field_gold = False
            self._field_lock_kept = lock_star(self.device.image) is not None
            if self._field_lock_kept:
                # Still on from before: a tap would let go (12-24 00:32: on, off and on again in one visit)
                return True
            for _ in range(2):
                gold = self.is_field_locked_on()
                self.field_tap(FIGHT_LOCKON)
                # The view turns to what was locked: the plate next to the crosshair is not its own yet, and one may
                # come into the picture. The next picture is from after that, however long reading it takes
                for _ in self.loop(timeout=Timer(LOCK_SECONDS)):
                    pass
                on = self.is_field_locked_on()
                if on or not gold:
                    break
                # It was on, with its star out of the picture: that tap let go
            self._field_gold = gold and on
            self._field_idle = not on
            return True
        if self._field_own:
            self.field_attack()
        return True

    def field_locked_look(self):
        """
        The first look after a lock-on. Tasks that attack what stands still keep a record of what it turned to.
        """

    def field_lock_face(self):
        """
        Before a lock-on, which takes what stands in front of her, whatever that is.

        Returns:
            bool: If she turned or walked to an enemy she saw, for another look first
        """
        return False

    def field_look_on(self):
        """
        What stands still was not attacked from here. Tasks with FIELD_LOOKS turn or walk to what they saw.

        Returns:
            bool: False if there is nothing more to look for

        Pages:
            in: page_main
            out: page_main
        """
        return False

    def field_special_now(self):
        """
        The last look before something that does not fight yet is pressed: reading the names took up to seconds, a
        special kibo may have come since. Tasks of the open world look (FieldWorldGuard).

        Returns:
            bool: If a special kibo shows on a new screenshot
        """
        return False

    def field_special_kibo(self):
        """
        A special kibo (异色 / 星彩 / 闪光, 珍迹, 特殊奇波) known near the character. Tasks that know where the
        character is give it.

        Returns:
            tuple | None: Where it is, None if none is known near
        """
        return None

    def field_special_marker(self):
        """
        React to a special kibo whose marker field_special_kibo() saw, ('marker', ...)

        Returns:
            bool: If it is gone, the fight may go on
        """
        return False

    def field_clear(self):
        """
        Returns:
            bool: If it is proven that no special kibo stands here (FieldWorldGuard)
        """
        return False

    def field_strict(self, boss=None):
        """
        Args:
            boss (WorldBoss | None): The boss or elite to fight

        Returns:
            bool: If enemies that are not proven ordinary are left alone: the player's setting (SpecialKibo.Unproven),
                or a task that never attacks them (the kibo farm, except the boss of its route)
        """
        return unproven_strict(getattr(self, 'config', None))

    def field_unproven_log(self, zh, en):
        """
        The line for the player when something is not fought: what, and the setting that decided it.

        Args:
            zh (str): What is not fought, in Chinese
            en (str): The same in English
        """
        if unproven_strict(getattr(self, 'config', None)):
            logger.warning(f'{zh}：认不准是不是特殊奇波，不打（设置「奇波系统 → 特殊奇波」为严格保护） / '
                           f'{en}: may be a special kibo, not fought (Kibo > Special Kibo is Strict)')
        else:
            logger.warning(f'{zh}：认不准是不是特殊奇波，不打（定点刷种只用星结卡） / '
                           f'{en}: may be a special kibo, not fought (the farm uses star-link cards only)')

    def field_must_leave(self, groups=(), boss=None):
        """
        Asked before the first hit, also by the fights that do not go through field_fight(): if enemies that are not
        proven ordinary are left alone (field_strict) and these are not proven.

        Args:
            groups (tuple[int, ...]): world_enemy_group ids of the enemies, () if the caller does not know them
            boss (WorldBoss | None): The boss or elite to fight

        Returns:
            bool: True to press nothing and leave
        """
        if not self.field_strict(boss):
            return False
        if not groups and boss is not None:
            groups = (boss.enemy_group,)
        if enemy_proof(groups=groups) == PROOF_ORDINARY:
            return False
        # A boss is not covered by the scan
        return boss is not None or not self.field_clear()

    def field_kibo_away(self, plates=()):
        """
        Run away from a kibo: from plates on screen towards the other side and back, otherwise straight back.
        Any input also takes the control from native auto battle for a while, it does not swing at it either.

        Args:
            plates (list[KiboPlate]):
        """
        dx = 0.
        if plates:
            x = sum(plate.body[0] for plate in plates) / len(plates)
            dx = -0.7 if x > 640 else 0.7
        self.joystick_hold(dx=dx * JOYSTICK_RADIUS, dy=JOYSTICK_RADIUS, duration=KIBO_AWAY_RUN)

    def field_far_walk(self, bars):
        """
        Step toward a far enemy: its floating bar is thin and high on the screen. The width of the red fill is its HP,
        not the distance, and the bar of an elite or a boss sits at the top whatever the distance. Only walks when no
        close enemy or elite bar is on screen.

        Args:
            bars (list[EnemyBar]): Enemies on screen

        Returns:
            bool: If walked
        """
        if not bars or any(bar.y <= ENEMY_TOP_BAR_Y or bar.h > FAR_BAR_HEIGHT or bar.y >= 300 for bar in bars):
            return False
        dx = max(min((bars[0].center[0] - 640) / 320, 1.), -1.)
        self.control_release()
        self.joystick_hold(dx=dx * JOYSTICK_RADIUS, dy=-JOYSTICK_RADIUS, duration=0.6)
        return True

    def field_switch(self, hp, urgent=False):
        """
        The next member comes in now and then, at once when the one on the field is low

        Args:
            hp (float | None): hp_ratio(), None if the bar is not on screen
            urgent (bool): Emergency low-HP swap (`hp < FIELD_RETREAT_HP`) when a healthy teammate is available

        Returns:
            bool: If switched
        """
        since = self._field_switch.current_time()
        if since < (1.4 if urgent else 3):
            return False
        low = hp is not None and hp < FIELD_SWITCH_HP
        if not low and since < SWITCH_INTERVAL:
            return False
        # The side portraits are the other two in team order: taking the top one every time swaps two members
        # and never brings the third in. The healthiest one when low, otherwise top and bottom by turns
        side_hp = self.team_side_hp()
        now_sw = time.time()
        ctrl_sides = list(getattr(self, '_control_sides', ()) or ())
        ctrl_refused = getattr(self, '_control_refused', None) or {}
        urgent_tries = getattr(self, '_urgent_side_tries', None) or {}

        def _side_blocked(idx: int) -> bool:
            if urgent and urgent_tries.get(idx, 0) >= 2:
                return True
            if idx < len(ctrl_sides) and ctrl_sides[idx] is not None:
                return now_sw < ctrl_refused.get(ctrl_sides[idx], -1e18)
            return False

        if urgent:
            healthy_known = [
                i
                for i, h in enumerate(side_hp)
                if not _side_blocked(i) and h is not None and h >= FIELD_RETREAT_HP + 0.08
            ]
            safer_known = [
                i
                for i, h in enumerate(side_hp)
                if not _side_blocked(i) and h is not None and h >= max(0.08, (hp or 0.) + 0.04)
            ]
            any_visible_hp = any(h is not None for h in side_hp)
            unknown_slots = (
                []
                if any_visible_hp
                else [i for i, h in enumerate(side_hp) if not _side_blocked(i) and h is None]
            )
            if healthy_known:
                index = max(healthy_known, key=lambda i: side_hp[i])
            elif safer_known:
                index = max(safer_known, key=lambda i: side_hp[i])
            elif unknown_slots and getattr(self, '_urgent_null_tries', 0) < len(SIDE_PORTRAITS):
                # Glowing gold Ultimate-Ready border can occlude a healthy teammate's side HP bar (`None`);
                # try each non-refused `None` side slot once before declaring the whole team low.
                tries = getattr(self, '_urgent_null_tries', 0)
                self._urgent_null_tries = tries + 1
                index = unknown_slots[tries % len(unknown_slots)]
            else:
                return False
        elif low:
            # Never swap out a <45% HP dealer into `[None, None]` (KO'd), refused, or a lower-HP teammate
            better = [
                i
                for i, h in enumerate(side_hp)
                if not _side_blocked(i) and h is not None and h >= max(FIELD_SWITCH_HP, (hp or 0.) + 0.08)
            ]
            if not better:
                return False
            index = max(better, key=lambda i: side_hp[i])
        else:
            index = self._field_rotation % len(SIDE_PORTRAITS)
            self._field_rotation += 1
        if urgent:
            new_tries = dict(urgent_tries)
            new_tries[index] = new_tries.get(index, 0) + 1
            self._urgent_side_tries = new_tries
        text = 'unknown' if hp is None else f'{hp:.0%}'
        logger.info(f'Switch the member on the field, HP {text}, side {index} of {side_hp}')
        if hasattr(self, 'control_release'):
            self.control_release()
        self.field_tap(SIDE_PORTRAITS[index])
        self._field_switch.reset()
        return True

    def field_leave_combat(self, seconds=40, clear_frames=3, *, check_challenge=False, fight=False):
        """
        Out of a fight of the field before any menu: menus do not open in combat (交战状态下无法进行该操作, live
        12-18 after 编队; 12-15 MENU_GOTO_TEAM tapped until GameTooManyClickError). Run back until no enemy bar, no
        auto battle and no combo counter for `clear_frames` screenshots. After a blocked menu entry, also
        check for an active world challenge: the enemies can all be behind the camera.

        Args:
            seconds (int): Seconds of running back before giving up
            clear_frames (int): Screenshots without a fight that end it
            check_challenge (bool): After a blocked menu entry: an active world challenge counts as a fight too, and
                the fight is over only after FIELD_LEAVE_CLEAR seconds without any sign (enemies that chase come
                back on screen within them)
            fight (bool): Fight what fights first (field_fight, nothing started, special kibo never attacked, nothing
                at all under field_strict), run back only if that does not end it. Every retreat-only
                try in production failed (12-20 04:04, 12-22 00:01 and 01:34): the enemies chased, or the runs led back
                into their battle field

        Returns:
            bool: If out of the fight

        Pages:
            in: page_main
            out: page_main
        """
        from assets.combat.finish.asset import DEFEAT_CHECK, DEFEAT_REVIVE
        from assets.explore.asset import MG_SUBMAP_CHALLENGE_CHECK, MG_SUBMAP_RESTART
        from module.base.button import get_button
        from tasks.combat import enemy
        retreats = 0
        clear = Timer(1.5, count=clear_frames - 1)
        away = 1
        fought = not fight or self.field_must_leave()
        timeout = Timer(seconds).start()
        quiet = Timer(FIELD_LEAVE_CLEAR, count=clear_frames)
        for _ in self.loop(skip_first=False):
            if timeout.reached():
                logger.warning(f'Still in a fight after {seconds} s')
                return False
            if self.appear(DEFEAT_CHECK) and self.appear(DEFEAT_REVIVE):
                self.handle_world_revive()
                self.ui_goto_main()
                clear.clear()
                quiet.clear()
                continue
            if not self.is_in_main():
                if self.ui_additional():
                    continue
                clear.clear()
                quiet.clear()
                continue
            fighting = enemy.enemy_bars(self.device.image) or self.is_auto_fighting() or self.is_combo()
            # The restart link is lower when a second objective is present. Never press it.
            challenge = (check_challenge and self.appear(MG_SUBMAP_CHALLENGE_CHECK, similarity=0.75)
                         and get_button(MG_SUBMAP_RESTART).match_template(
                             self.device.image, search=(16, 282, 140, 372), similarity=0.70))
            if fighting and not fought:
                fought = True
                self.control_release()
                result = self.field_fight(timeout=FIELD_LEAVE_FIGHT, provoke=False, shiny_action='abort')
                logger.info(f'Fought back before the menu: {result}')
                clear.clear()
                quiet.clear()
                timeout.reset()
                continue
            if fighting or challenge:
                clear.clear()
                quiet.clear()
                self.control_release()
                # Away from the battle field (20 m around the enemy group) and never back into it: back from an enemy
                # on screen, forward from a challenge whose enemies are behind the camera, then the same way turned
                # to one side and the other if a cliff holds the run. The 12-20 square of back, right, forward, left
                # ran back to where the fight was
                if not retreats:
                    away = 1 if fighting else -1
                dx, dy = FIELD_LEAVE_HEADINGS[retreats % len(FIELD_LEAVE_HEADINGS)]
                if away > 0 and dx == 0:
                    self.field_retreat()
                else:
                    self.joystick_hold(dx=dx * JOYSTICK_RADIUS, dy=dy * away * JOYSTICK_RADIUS,
                                       duration=FIELD_RETREAT_RUN)
                retreats += 1
                continue
            if check_challenge:
                if quiet.start().reached():
                    return True
            elif clear.start().reached():
                return True
        return False

    def field_retreat(self):
        """
        Run back, away from what the camera looks at: the enemy locked on
        """
        logger.info('Retreat')
        self.joystick_hold(dx=0, dy=JOYSTICK_RADIUS, duration=FIELD_RETREAT_RUN)

    def field_fight(
        self,
        timeout=240,
        skip_first_screenshot=True,
        provoke=False,
        catch_hp=0.,
        boss=None,
        shiny_action=None,
        on_shiny=None,
        groups=(),
    ):
        """
        Fight what is around until nothing is left on screen. Nothing is attacked that does not fight, and no input
        is made next to a kibo that is not fighting (see KIBO_GUARD_AREA).

        Args:
            timeout (int): Seconds a fight may take
            provoke (bool): The caller knows that enemies stand here (a quest fight, an elite at its spot): what
                stands still is locked on to, and attacked if it is surely one of them, see field_start(). False:
                nothing starts a fight
            catch_hp (float): >0 to stop combat once top boss HP <= `catch_hp` (and throttle attacks inside
                `(catch_hp, catch_hp + STAGE2_MARGIN]`). Returns `'catch_ready'` instead of killing the boss.
            boss (WorldBoss | None): Expected boss/elite for the shiny/special name guard
            shiny_action (str | None): `'abort'` (retreat immediately without attacking) or `'starlink_only'`
            on_shiny (callable | None): Optional `(name, screenshot_path)` callback when a special boss spawns
            groups (tuple[int, ...]): world_enemy_group ids of the enemies if the caller knows them, `boss` has its own

        Returns:
            str: 'win' fought and nothing left, 'none' nothing to fight here,
                'retreat' HP of the member on the field went low, 'avoid' a kibo stayed next to the fight,
                'shiny' special/shiny boss encountered and aborted safely,
                'shiny_starlink' special/shiny boss encountered with `shiny_action == 'starlink_only'`,
                'catch_ready' boss HP reached `<= catch_hp`, 'timeout',
                'unproven' left without a hit, the enemies may be special kibo (field_must_leave)

        Pages:
            in: page_main
            out: page_main
        """
        logger.hr('Field fight', level=2)
        if boss is None:
            boss = getattr(self, '_field_fight_boss', None)
        if shiny_action is None:
            shiny_action = getattr(self, '_field_fight_shiny_action', 'abort')
        if self.field_must_leave(groups, boss):
            self.field_unproven_log('这场战斗', 'This fight')
            self.field_leave_combat()
            logger.attr('FieldFight', 'unproven')
            return 'unproven'
        # A look at what stands still takes over a second as it is
        self.device.screenshot_interval_set('combat' if not (provoke and self.FIELD_LOOKS) else None)
        self.field_timers_reset()
        fought = False
        locked = False
        start = time.time()
        idle = Timer(FIELD_END, count=3)
        engage = Timer(FIELD_ENGAGE, count=6).start()
        holds = 0
        looks_on = 0
        self._field_idle = False
        aways = 0
        boss_seen = boss_name_reads = 0
        boss_since = 0.
        boss_confirmed_normal = 0
        boss_shiny_hits = 0
        boss_name_checked_at = 0.
        # Bars and plates of the last frame: one alone counts from its second frame, a red effect may look like a
        # bar, the flash of a skill like the icon of a plate
        bars_shown = Timer(FIELD_CONFIRM, count=1)
        last_plates = []
        result = 'timeout'
        # Native auto battle fights without a click, the stuck detector must not count it as stuck
        stuck_timer = Timer(10).start()
        # Grace window after an emergency low-HP tag-in swap so the HUD HP bar can update before deciding to retreat
        urgent_grace = Timer(1.8, count=3)
        # Re-lock & sprint gap-close when an engaged boss leaps out of melee range (combo drops to False for >= 2.4s)
        boss_no_hit = Timer(2.4, count=5)
        # Keep Phase-2 boss combat alive up to 12s while golden target-lock persists even if red HP bar hid
        boss_lock_hold = Timer(12.0, count=20)
        boss_relock_at = 0.
        combo_ever_seen = False
        lowest_boss_hp = 1.0
        # A boss to catch whose HP is not readable is not hit
        boss_was_read = False
        boss_unread = Timer(BOSS_UNREAD_SECONDS, count=5)
        catch_shown = Timer(FIELD_CONFIRM, count=1)
        low_hp_streak = 0
        last_ctrl_switch_at = 0.
        self._urgent_null_tries = 0
        # The controller fights by hand from the first look that needs it on (tasks/combat/controller.py)
        manual = False
        prev_disable_hp_lock = getattr(self, '_control_disable_hp_lock', False)
        self._control_disable_hp_lock = True
        try:
            for _ in self.loop(skip_first=skip_first_screenshot and self.device.has_cached_screenshot()):
                if time.time() - start > timeout:
                    logger.warning('Field fight timeout')
                    break
                if stuck_timer.reached():
                    self.device.stuck_record_clear()
                    stuck_timer.reset()

                from assets.combat.finish.asset import DEFEAT_CHECK, DEFEAT_REVIVE
                if self.appear(DEFEAT_CHECK) and self.appear(DEFEAT_REVIVE):
                    self.control_release()
                    self.handle_world_revive()
                    self.ui_goto_main()
                    result = 'retreat'
                    break

                special = self.field_special_kibo()
                if special is not None:
                    self._field_kibo_at = self._field_special_at = time.time()
                if special is not None and special[0] == 'marker':
                    # Its marker is on screen: no attack from here on, star-link as the player set it, then the fight
                    # goes on without it, or is left to it
                    self.control_release()
                    if not self.field_special_marker():
                        self.field_leave_combat()
                        result = 'avoid'
                        break
                    locked = False
                    self._manual_locked = False
                    bars_shown.clear()
                    last_plates = []
                    continue
                if special is not None:
                    # Nothing pressed near a special kibo, not even the lock: away, then look again
                    self.control_release()
                    if aways >= KIBO_AWAY_TRIES:
                        logger.warning(f'A special kibo stays near {special}, leave the fight')
                        result = 'avoid'
                        break
                    logger.warning(f'A special kibo is near {special}: no attack, move away')
                    aways += 1
                    self.field_kibo_away()
                    locked = False
                    self._manual_locked = False
                    bars_shown.clear()
                    last_plates = []
                    continue

                # Its HP on its last bar: 1.0 while there is one more below the bar shown
                bar = boss_bar(self.device.image)
                boss_hp = bar.last if bar is not None else None
                if bar is not None:
                    now = time.time()
                    if not boss_seen:
                        boss_since = now
                    boss_seen += 1
                    boss_was_read = boss_was_read or boss_hp is not None
                    if boss_confirmed_normal < 2 and (
                        boss_seen == 1 or boss_shiny_hits > 0
                        or now - boss_name_checked_at >= (
                            FIELD_CONFIRM if boss_name_reads < 2 else BOSS_NAME_OCR_INTERVAL)
                    ):
                        boss_name_reads += 1
                        boss_name_checked_at = now
                        boss_name = boss_name_ocr(self.device.image)
                        if boss_name_is_special(boss_name, boss=boss):
                            self.control_release()
                            boss_shiny_hits += 1
                            explicit_kw = boss_name_says_special(boss_name)
                            if explicit_kw or boss_shiny_hits >= 2:
                                logger.warning(f'发现异色/特殊头目 {boss_name}')
                                shot = mask_and_save_boss_screenshot(self.device.image, prefix='shiny_boss')
                                self._notify_shiny_boss(boss_name, shot=shot, shiny_action=shiny_action)
                                if on_shiny is not None:
                                    on_shiny(boss_name, shot)
                                if shiny_action == 'starlink_only':
                                    result = 'shiny_starlink'
                                    break
                                self.field_retreat()
                                result = 'shiny'
                                break
                            continue
                        elif boss_name:
                            boss_shiny_hits = 0
                            boss_confirmed_normal += 1
                    if catch_hp > 0 and boss_hp is not None and 0.0 < boss_hp <= catch_hp:
                        self.control_release()
                        if not catch_shown.start().reached():
                            # An effect over its dots or its bar shows on one look
                            continue
                        if self.is_auto_fighting():
                            # Take control from native auto battle without hitting the boss
                            self.joystick_hold(dx=0, dy=JOYSTICK_RADIUS, duration=0.1)
                        logger.info(f'Boss HP {boss_hp:.1%} <= catch_hp {catch_hp:.1%}, ready for Star-link')
                        result = 'catch_ready'
                        break
                    catch_shown.clear()
                else:
                    boss_seen = boss_name_reads = 0
                    catch_shown.clear()

                bars = enemy_bars(self.device.image)
                # Dedicated WorldBoss arenas already enforce 40m census (`field_special_kibo`) and shiny-name OCR;
                # skip 0.70 plate false positives on boss fire orbs so `field_kibo_away` never leashes a 3% boss
                self._field_starting = provoke and not fought
                near = self.field_kibo_plates() if boss is None or self._field_starting else []
                if near:
                    self._field_kibo_at = time.time()
                plates = near if boss is None else []
                auto = self.is_auto_fighting()
                combo = self.is_combo()
                if not bars:
                    bars_shown.clear()
                seen = bool(bars) and bars_shown.start().reached()
                kibo = bool(
                    plates
                    and last_plates
                    and any(
                        math.hypot(p.icon[0] - lp.icon[0], p.icon[1] - lp.icon[1]) <= KIBO_PLATE_PERSIST_PX
                        for p in plates
                        for lp in last_plates
                    )
                )
                last_plates = plates
                if combo:
                    combo_ever_seen = True
                boss_active = bar is not None and boss_seen >= 2 and now - boss_since >= FIELD_CONFIRM
                eff_final_hp = boss_hp
                boss_unknown = catch_hp > 0 and boss_hp is None and (bar is not None or boss_was_read)
                if catch_hp > 0 and eff_final_hp:
                    # The HP of a boss only goes down: a frame read as an upper bar (1.0) after its last bar showed
                    # 15 % let ultimates go and killed it (live 12-21, twice)
                    lowest_boss_hp = min(lowest_boss_hp, eff_final_hp)
                    eff_final_hp = min(eff_final_hp, lowest_boss_hp + BOSS_HP_NOISE)
                primary_active = bool(seen or boss_active or auto or combo)
                if primary_active:
                    boss_lock_hold.clear()
                boss_locked = False
                if (
                    not primary_active
                    and boss is not None
                    and (catch_hp <= 0 or boss_was_read)
                    and fought
                    and not plates
                    and self.is_field_locked_on()
                ):
                    if not boss_lock_hold.started():
                        boss_lock_hold.start()
                    boss_locked = not boss_lock_hold.reached()
                if primary_active or boss_locked:
                    if not fought and self.FIELD_LOOKS:
                        self.device.screenshot_interval_set('combat')
                    fought = True
                    idle.clear()
                    if plates and not kibo:
                        # A plate on this frame only: nothing pressed until the next frame tells
                        self.control_release()
                        continue
                    if kibo:
                        # Enemies fight next to a kibo that does not: away from it first, then fight
                        self.control_release()
                        if aways >= KIBO_AWAY_TRIES:
                            logger.warning(f'A kibo stays next to the fight {plates}, leave the fight')
                            result = 'avoid'
                            break
                        logger.warning(f'A kibo is next to the fight {plates}: move away from it first')
                        aways += 1
                        self.field_kibo_away(plates)
                        locked = False
                        self._manual_locked = False
                        bars_shown.clear()
                        last_plates = []
                        continue
                    retreat_hp = 0.08 if boss is not None else FIELD_RETREAT_HP
                    hp = self.hp_ratio() if self.is_hp_bar() else None
                    now_hp = time.time()
                    if hp is not None and hp >= retreat_hp:
                        low_hp_streak = 0
                        self._urgent_null_tries = 0
                        self._urgent_side_tries = {}
                        urgent_grace.clear()
                    elif hp is not None and hp < retreat_hp:
                        low_hp_streak += 1
                    if (boss is None and bar is None and not seen
                            and time.time() - self._field_kibo_at < KIBO_QUIET_FIGHT):
                        # The kibo of a look ago is out of the picture and no bar says what is fought: wait for one
                        self.control_release()
                        if low_hp_streak >= 2:
                            logger.warning(f'HP of the member on the field is {hp:.0%} next to a kibo')
                            self.field_retreat()
                            result = 'retreat'
                            break
                        continue
                    # By hand the controller swaps a low member itself
                    if not manual and self.field_switch(hp):
                        low_hp_streak = 0
                        continue
                    # Require >=2 consecutive low-HP frames (outside tag-in flash) before urgent swap/retreat;
                    # during the 1.6s grace window fall through to `control_step` so dodges/ultimates keep firing!
                    if hp is not None and hp < retreat_hp and low_hp_streak >= 2:
                        in_grace = (urgent_grace.started() and not urgent_grace.reached()) or (
                            now_hp - last_ctrl_switch_at < 1.6
                        )
                        if not in_grace:
                            if manual and self.field_switch(hp, urgent=True):
                                low_hp_streak = 0
                                urgent_grace.reset()
                                continue
                            if boss is None:
                                logger.warning(f'HP of the member on the field is {hp:.0%}')
                                self.control_release()
                                self.field_retreat()
                                result = 'retreat'
                                break
                    if auto and catch_hp <= 0:
                        # Native auto battle has it (skipped in catch_hp mode so APC owns the cutoff)
                        self.control_release()
                        continue
                    if not manual:
                        manual = True
                        self.control_reset(keep_team=True, record_ocr=False)
                        self._control_is_boss = boss is not None
                    if boss is None and self.field_far_walk(bars):
                        self._manual_locked = False
                        continue
                    if boss_unknown:
                        # The value of a look before says nothing about the hits since: 85.8 % stayed in the log while
                        # the bar fell to 2 % (live 12-22, 阿玛尔蒂亚)
                        self.control_release()
                        if auto:
                            # Native auto battle hits on, a push of the joystick takes over from it
                            self.joystick_hold(dx=0, dy=JOYSTICK_RADIUS, duration=0.1)
                        if not boss_unread.started():
                            boss_unread.start()
                            if bar is None and not self.is_field_locked_on():
                                self.field_tap(FIGHT_LOCKON)
                        elif boss_unread.reached():
                            logger.warning(f'HP of the boss not readable for {BOSS_UNREAD_SECONDS}s, no more hits')
                            break
                        continue
                    boss_unread.clear()
                    if boss is not None and (catch_hp <= 0 or eff_final_hp is None or eff_final_hp > catch_hp + 0.05):
                        now_gap = time.time()
                        if (
                            len(bars) >= 2
                            and getattr(self, '_control_hp_locked', False)
                            and now_gap - boss_relock_at >= 4.5
                        ):
                            boss_relock_at = now_gap
                            self.field_tap(FIGHT_LOCKON)
                            self._manual_locked = True
                        if combo:
                            boss_no_hit.clear()
                        elif combo_ever_seen and (bar is not None or boss_locked):
                            if not boss_no_hit.started():
                                boss_no_hit.start()
                            elif boss_no_hit.reached():
                                hp_disp = f'{bar.ratio:.1%}' if bar is not None and bar.ratio is not None else '?'
                                logger.info(
                                    f'Boss HP {hp_disp} with no hits landing for >=2.4s: '
                                    f'closing gap onto target'
                                )
                                self.control_release()
                                if not self.is_field_locked_on():
                                    self.field_tap(FIGHT_LOCKON)
                                self.joystick_hold(dx=0, dy=-JOYSTICK_RADIUS, duration=0.85)
                                self._manual_locked = True
                                self._control_hp_locked = False
                                self._control_boss_hp_flat_since = None
                                self._control_boss_hp_flat_hits = 0
                                boss_no_hit.reset()
                                continue
                        else:
                            boss_no_hit.clear()
                    eff_boss_hp = eff_final_hp
                    throttle = bool(
                        catch_hp > 0 and eff_boss_hp is not None and eff_boss_hp <= catch_hp + STAGE2_MARGIN
                    )
                    # No ultimates or kibo skills once a burst could take the boss past its threshold: one ultimate
                    # took 森彩灵蝶 from 71 % to 18 % (live 12-20)
                    # Weakening a boss to catch it: no ultimates and kibo skills at all, a multi-bar boss reads 100 %
                    # on its upper bars and one ultimate took 森彩灵蝶 from 71 % to 18 % (live 12-20/21)
                    hold_burst = bool(catch_hp > 0)
                    if hold_burst:
                        act = self.control_step(bars, throttle=throttle, no_burst=True)
                    else:
                        act = self.control_step(bars, throttle=throttle)
                    if catch_hp > 0:
                        hp_text = f'{eff_boss_hp:.1%}' if eff_boss_hp is not None else '?'
                        logger.info(f'[BossWeaken] {act} at {hp_text}{" (throttle)" if throttle else ""}')
                    if act == 'switch':
                        last_ctrl_switch_at = time.time()
                        low_hp_streak = 0
                    continue

                # Nothing fights on screen: nothing is pressed, what attacks shows up again with its bar or the counter
                if fought:
                    self.control_release()
                    if not idle.started():
                        if boss is not None and not self.is_field_locked_on():
                            # Re-lock camera once in case an agile boss (e.g. 幻域兽·阿玛尔蒂亚) leaped behind us
                            self.field_tap(FIGHT_LOCKON)
                        idle.start()
                    if idle.reached():
                        logger.info('Nothing left on screen, the fight is over')
                        result = 'win'
                        break
                    continue
                # Nothing fights yet: wait a moment, then look around, an outward spiral like the commission walk. A
                # creature that does not fight is never attacked to start one, except enemies the caller knows of
                # (provoke)
                look_on = provoke and self.FIELD_LOOKS
                if not engage.reached() and not (look_on and self._field_idle):
                    if provoke and not boss_unknown:
                        locked = self.field_start(near, locked)
                    continue
                if look_on and bars:
                    # A bar on its first look: the next one tells if an enemy fights
                    continue
                if look_on:
                    looks_on += 1
                    if looks_on > self.FIELD_LOOKS or not self.field_look_on():
                        logger.info('Nothing to fight here')
                        result = 'none'
                        break
                    self.device.stuck_record_clear()
                    locked = self._field_idle = False
                    engage = Timer(FIELD_ENGAGE_LOOK, count=3).start()
                    continue
                max_holds = 2 if provoke else len(WALK_SPIRAL) // 2
                if holds >= max_holds:
                    logger.info('Nothing to fight here')
                    result = 'none'
                    break
                dx, dy, duration = WALK_SPIRAL[holds]
                holds += 1
                self.device.stuck_record_clear()
                self.joystick_hold(dx=dx * JOYSTICK_RADIUS, dy=dy * JOYSTICK_RADIUS, duration=min(duration, 2.5))
                locked = False
                engage = Timer(3.5 + LOCK_SECONDS if provoke else 6, count=2 if provoke else 3).start()
                continue
        finally:
            self._field_starting = False
            if fought:
                self._special_fight_at = time.time()
            self._control_disable_hp_lock = prev_disable_hp_lock
            if manual:
                self.control_end()
        self.device.screenshot_interval_set()
        logger.attr('FieldFight', result)
        return result

    """
    Hooks of the world navigation (tasks/map/world World) and of the walk: a route task that mixes
    FieldCombat in before World fights what attacks it on the way.
    """

    def is_world_combat(self):
        """
        Returns:
            bool: If native auto battle fights something in reach. Never where it would only be left: a walk that
                does not stop gets away best
        """
        return self.is_auto_fighting() and not self.field_must_leave()

    def handle_world_combat(self):
        """
        Returns:
            bool: If handled, the walk goes on after the fight (or away from a kibo it was next to)
        """
        return self.field_fight() in ('win', 'none', 'avoid', 'shiny')

    def handle_walk_combat(self):
        """
        The walk of the navigation saw a fight start (HP lost, or the banner)

        Returns:
            bool: True to walk on, False to end the walk ('combat')
        """
        if self.field_must_leave():
            from tasks.map.control.state import NavState

            return NavState.handle_walk_combat(self)
        return self.field_fight() in ('win', 'none', 'avoid', 'shiny')


class FieldWorldGuard:
    """
    Mixin of the open-world tasks that fight (FieldCombat with World, before FieldCombat in the bases): a special kibo
    the census of the big map saw near the minimap position counts as near, nothing is pressed there.
    """

    def field_special_kibo(self):
        """
        Returns:
            tuple | None: (kind, x, z, last seen) of a special kibo within SPECIAL_KIBO_METRES, None if none known.
                Kind 'marker' for one whose marker is on screen
        """
        sight = self.special_look_now()
        if sight is not None:
            return 'marker', *(sight.position or self.minimap.position or (0., 0.)), time.time()
        if (hasattr(self.minimap, 'update') and getattr(self.minimap, 'map', None) is not None
                and self.minimap.position is not None and self.device.image is not None
                and (not hasattr(self, 'is_in_main') or self.is_in_main())
                and time.time() - getattr(self.minimap, 'position_time', 0.) >= SPECIAL_KIBO_REFRESH):
            self.minimap.update(self.device.image, rotation=False)
        plane, position = self.minimap.plane, self.minimap.position
        if not plane or position is None:
            return None
        return special_kibo_near(self.config, plane, position, metres=SPECIAL_KIBO_METRES,
                                 since=time.time() - SPECIAL_KIBO_AGE)

    def field_special_marker(self):
        return self.handle_special_marker()

    def field_special_now(self):
        self.device.screenshot()
        if not self.is_special_here():
            return False
        logger.warning('A special kibo is near, no fight is started')
        return True

    def field_clear(self):
        return self.special_clear_scan()
