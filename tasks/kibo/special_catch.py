"""
The reaction to a special kibo nearby (SpecialWatch.handle_special_marker): walk to it by its marker, read its name,
do what the player chose for its kind.

catch       star-link with the best card allowed until it is caught, gone, or the cards kept back are reached. It is
            never attacked; the follower kibo is put away and native auto battle is held off. A card flies only while
            its marker or the word SPECIAL of its plate (tasks/kibo/special_plate.py) is above the crosshair
notify      one push message, the task goes on
wait        one push message, then APC stops for the player
weaken      珍迹 only (weaken_catch)

珍迹: 星云伊欧 and 绒心布里尼, at most one per map, new on Monday and Thursday, two star-links of each a week. The
client data gives a catch HP to bosses only, so star-link opens at any HP and a low HP only raises the rate. A defeated
kibo can not be linked [players' guides], it is lost until the next refresh. So the rate is read first, which hits
nothing, and only a low one is raised by single hits. A 珍迹 kibo can be a 异色 / 闪光 / 星彩 one as well (0.5 % of
them): any tag or marker means cards only.
"""
import math
import re

from alasio.base.timer import Timer
from alasio.logger import logger

from module.exception import RequestHumanTakeover
from module.ocr.ocr import Ocr
from tasks.combat.enemy import enemy_bars
from tasks.combat.field import FIGHT_LOCKON
from tasks.kibo.catch import AIM_GAIN, AIM_GAIN_Y, AIM_ON, CROSSHAIR, wild_fly_sweep
from tasks.kibo.farm import SHINY_THROWS
from tasks.kibo.kibo import KiboCatch
from tasks.kibo.marker import marker_bearing, marker_over_crosshair, marker_turn, special_markers
from tasks.kibo.plate import has_label, kibo_plates
from tasks.kibo.shiny import plate_name
from tasks.kibo.special import FIGHT_HIDES, KIND_CN, RARE, special_kind, special_reaction, special_where
from tasks.kibo.special_plate import read_special, special_plates
from tasks.map.control.waypoint import Waypoint
from tasks.map.resource.resource import distance

# Star-link from this close, metres; farther only if there is no way closer (it reaches ~26 m)
CATCH_METRES = 10.
CATCH_REACH = 25.
# The marker goes out within about 12 m. This close to where it was seen last, its plate is looked for
CLOSE_METRES = 16.
# From another side, when something is between: metres from it, and the sides, degrees from where it was tried first
AROUND_METRES = 8.
AROUND_TURNS = (60, -60, 120, -120, 180)
# Seconds for one special kibo, walks between looks, throws between two looks at the HP, looks without a sign of it in
# a fight before it is left
SPECIAL_SECONDS = 420
APPROACH_STEPS = 8
SPECIAL_THROWS = 3
LOST_LOOKS = 4
# The aim at its own sign: seconds, px of its body from the crosshair, looks without a lock there, finger offsets that
# look for a sign out of the picture, and where the word is once it is locked. Its body is so many px x metres below
# the marker. The release while the finger moves, as the throw that caught the first one (12-22)
AIM_SECONDS = 25
AIM_NEAR = (45, 90)
AIM_UNLOCKED = 6
AIM_LOOK = ((0, 0), (0, -25), (0, 25), (-40, 0), (40, 0))
AIM_WORD = (640, 275)
AIM_WORD_REACH = (110, 85)
MARKER_BODY = 680.
SPECIAL_RELEASE_STEPS = 6
# Below this HP the character runs first, twice at most
ESCAPE_HP = 0.3
ESCAPES = 2
# Seconds without the marker after a catch: it was the special one
GONE_SECONDS = 2.5
# Card colours thrown, best first, by SpecialKibo.Card
CARD_ORDER = {
    'best': ('gold', 'purple', 'blue'),
    'purple': ('purple', 'blue'),
    'blue': ('blue', 'green'),
}
# 珍迹: throws at full HP before it is weakened, hits between two looks at the rate, hits at most, one hit that takes
# this share of its bar ends the hitting, and so does a bar this short. Levels it may be above the team
RARE_FULL_THROWS = 2
RARE_HITS = 2
RARE_HITS_MAX = 40
RARE_HIT_SHARE = 0.20
RARE_LOW_SHARE = 0.35
RARE_LEVEL_MARGIN = 5
# Star-links of each 珍迹 species a week
RARE_WEEK = 2


class SpecialKiboCatch(KiboCatch):
    # No look for the marker on its own walks
    SPECIAL_WATCH = False
    kibo_on_way = ''

    special_name = ''
    special_shot = ''
    # Where it is for the player (special_where), '' if unknown
    special_place = ''
    _special_seen_saved = False
    # Where it was seen last, world (x, z); the sides it was tried from (special_around), and the first of them
    _special_at = None
    _special_side = 0
    _special_from = 0.
    # Star-link throws at the sign of a special kibo only (special_aim)
    _special_only = False
    _special_word = None

    """
    Record
    """

    def field_must_leave(self, groups=(), boss=None):
        # Whatever fights on its walks can be the special one: the walk goes on, nothing is hit back. The hits at a
        # 珍迹 kibo (rare_hit) do not ask
        return True

    def special_frame(self, what):
        """
        Keep a UID-masked frame, the evidence of what a special kibo looks like.

        Returns:
            str: Path, '' if not saved
        """
        from tasks.combat.boss_catch import mask_and_save_boss_screenshot
        return mask_and_save_boss_screenshot(self.device.image, prefix=f'special_{what}')

    def special_report(self, status, kind, action):
        """
        Record (config/<config>.kibo_shiny.json), dashboard, push message.

        Args:
            status (str): 'seen', 'caught', 'left'
            kind (str): Kind or ''
            action (str): What APC did, for the message
        """
        from module.notify import notify_shiny
        from tasks.kibo.shiny import ShinyRecord
        from tasks.map.keywords import MapPlane
        label = f'{KIND_CN[kind]}奇波'
        if self.special_name:
            label += f' {self.special_name}'
        plane, position = self.minimap.plane, self.minimap.position
        record = ShinyRecord.for_config(self.config)
        record.add(status, label, plane=plane, position=position, screenshot=self.special_shot)
        record.save()
        with self.config.batch_set():
            if status == 'caught':
                self.config.KiboShinyCaught.add()
            elif not self._special_seen_saved:
                self.config.KiboShinySeen.add()
                self._special_seen_saved = True
        plane_obj = MapPlane.find(plane) if plane else None
        # The label carries the status: the message of the catch is not a repeat of the one of the sighting
        notify_shiny(self.config, label=label + ('（已抓到）' if status == 'caught' else ''),
                     plane=plane_obj.cn if plane_obj is not None else '', position=position, action=action,
                     screenshot=self.special_shot)

    """
    Approach
    """

    def special_marker(self, seconds=1.2):
        """
        Returns:
            SpecialMarker | None: The best marker within a moment
        """
        for _ in self.loop(timeout=seconds, skip_first=False):
            if not self.is_in_main():
                self.ui_additional()
                continue
            markers = special_markers(self.device.image)
            if markers:
                return markers[0]
        return None

    def special_search(self):
        """
        The marker is not in view: look around, then get on the mount, which makes the game search 100 m around.

        Returns:
            SpecialMarker | None:
        """
        if self.is_special_hidden():
            # A fight hides it everywhere
            return None
        marker = self.special_marker(seconds=FIGHT_HIDES)
        if marker is not None:
            return marker
        for _ in range(3):
            self.joystick.camera_turn(90)
            marker = self.special_marker(seconds=0.8)
            if marker is not None:
                return marker
        if not self.is_field_combat() and self.mount_set(True):
            marker = self.special_marker(seconds=4)
            self.ensure_on_foot()
            return marker
        return None

    def special_escape(self):
        """
        Low HP: run back, nothing is hit
        """
        logger.warning(f'HP {self.hp_ratio():.0%} near a special kibo, run away first')
        self.field_kibo_away()
        self.field_retreat()

    def special_face(self):
        """
        Turn the camera until the kibo is ahead, for its direction (special_place). On the ellipse the marker only
        tells the side.
        """
        for _ in range(5):
            marker = self.special_marker()
            if marker is None:
                return
            turn = marker_turn(marker) if marker.side else 0.
            if not turn:
                camera = self.minimap.update(self.device.image).camera
                if camera is not None:
                    self.special_place = special_where(marker.distance, marker_bearing(marker, camera),
                                                       high=marker.side == 'up')
                return
            self.joystick.camera_turn(turn)

    def special_sign(self, seconds=1.2):
        """
        Returns:
            SpecialMarker | SpecialPlate | None: The best marker within a moment, else its plate: close by and in a
                fight the word SPECIAL above its name takes the place of the marker
        """
        for _ in self.loop(timeout=seconds, skip_first=False):
            if not self.is_in_main():
                self.ui_additional()
                continue
            signs = special_markers(self.device.image) or special_plates(self.device.image)
            if signs:
                return min(signs, key=lambda sign: bool(sign.side))
        return None

    def special_locate(self, sign):
        """
        Remember where it stands (_special_at), from a sign on screen.

        Returns:
            tuple[float, float, float | None]: Its bearing, metres, and the camera's, None if the camera is unreadable
        """
        result = self.minimap.update(self.device.image)
        here, camera = result.position or self.minimap.position, result.camera
        if camera is None:
            return 0., 0., None
        bearing = marker_bearing(sign, camera)
        if here is not None and sign.distance and not sign.side:
            self._special_at = (here[0] + sign.distance * math.sin(math.radians(bearing)),
                                here[1] + sign.distance * math.cos(math.radians(bearing)))
        return bearing, sign.distance or CATCH_METRES * 2, camera

    def special_turn(self):
        """
        Turn to where it was seen last.
        """
        here = self.minimap.position
        if self._special_at is not None and here is not None and distance(here, self._special_at) > 1:
            self.camera_set(math.degrees(math.atan2(self._special_at[0] - here[0], self._special_at[1] - here[1])),
                            threshold=10)

    def special_metres(self):
        """
        Returns:
            float: To where it was seen last, inf if unknown
        """
        here = self.minimap.position
        if self._special_at is None or here is None:
            return math.inf
        return distance(here, self._special_at)

    def special_around(self):
        """
        A rock or a bush is between: the kibo is locked from another side of it. The sides are gone through over the
        whole catch, the next one with each call.

        Returns:
            SpecialMarker | SpecialPlate | None: Its sign from there

        Pages:
            in: page_main
            out: page_main, on foot
        """
        while self._special_at is not None and self._special_side < len(AROUND_TURNS):
            here = self.minimap.position
            if here is None:
                return None
            if self._special_side == 0:
                self._special_from = math.atan2(here[0] - self._special_at[0], here[1] - self._special_at[1])
            angle = self._special_from + math.radians(AROUND_TURNS[self._special_side])
            self._special_side += 1
            spot = (self._special_at[0] + AROUND_METRES * math.sin(angle),
                    self._special_at[1] + AROUND_METRES * math.cos(angle))
            logger.info(f'Special kibo, from another side: ({spot[0]:.0f}, {spot[1]:.0f})')
            self.world_goto(self.minimap.plane, spot, threshold=3., allow_teleport=False)
            self.ensure_on_foot()
            self.special_turn()
            sign = self.special_sign()
            if sign is not None:
                self.special_locate(sign)
                return sign
        return None

    def special_approach(self, position=None, around=False):
        """
        Walk to the kibo until it is close and in the middle of the screen.

        Args:
            position (tuple[float, float] | None): Where it was estimated to be
            around (bool): It could not be locked from here: from another side

        Returns:
            SpecialMarker | SpecialPlate | None: Its sign, None if it is not here (any more) or there is no way to it

        Pages:
            in: page_main
            out: page_main, on foot
        """
        self.ensure_on_foot()
        if position is not None:
            self._special_at = position
        if around:
            sign = self.special_around()
            if sign is not None:
                return sign
        nearest = math.inf
        blocked = turns = 0
        sides = set()
        gone_to = position is None
        for _ in range(APPROACH_STEPS + 6):
            marker = self.special_sign()
            if marker is None and self.special_metres() <= CLOSE_METRES:
                # So close the marker is gone, its plate is off screen or behind something
                self.special_turn()
                return self.special_sign() or self.special_around()
            if marker is None:
                if not gone_to:
                    gone_to = True
                    self.goto(Waypoint(position, threshold=CATCH_METRES, timeout=40))
                    continue
                marker = self.special_search()
                if marker is None:
                    return None
            if marker.side not in sides:
                # A frame of the marker at each edge and on screen, for the detector's tests
                sides.add(marker.side)
                self.special_frame(f'marker_{marker.side or "inside"}_{marker.distance}m')
            turn = marker_turn(marker) if marker.side else 0.
            if turn and turns < 4:
                turns += 1
                self.joystick.camera_turn(turn)
                continue
            turns = 0
            bearing, metres, camera = self.special_locate(marker)
            here = self.minimap.position
            if camera is None:
                self.joystick.camera_turn(30)
                continue
            self.special_place = special_where(marker.distance, bearing, high=marker.side == 'up')
            if metres <= CATCH_METRES or (blocked and metres <= CATCH_REACH):
                self.camera_set(bearing, threshold=8)
                return self.special_sign() or marker
            if blocked >= 2 or here is None:
                logger.warning(f'No way closer to the special kibo than {metres:.0f} m')
                return self.special_around()
            # A distance in the air or down a cliff is longer than the way on the map: at most what is left of it
            step = metres - CATCH_METRES * 0.7
            target = (here[0] + step * math.sin(math.radians(bearing)),
                      here[1] + step * math.cos(math.radians(bearing)))
            self.goto(Waypoint(target, threshold=3., blocked_threshold=6., timeout=30))
            if metres >= nearest - 3 or (self.minimap.position is not None
                                         and distance(self.minimap.position, here) < 2):
                blocked += 1
            nearest = min(nearest, metres)
        return None

    def special_read_name(self, marker=None):
        """
        Name on the plate nearest to the marker (or to the middle of the screen).

        Returns:
            str: '' if no plate can be read
        """
        point = marker.point if marker is not None else (640, 300)
        for _ in self.loop(timeout=1.5, skip_first=False):
            plates = [p for p in kibo_plates(self.device.image) if has_label(self.device.image, p)]
            if not plates:
                continue
            plate = min(plates, key=lambda p: math.dist(p.icon, point))
            name = plate_name(self.device.image, plate)
            if name:
                self._special_plate = plate
                return name
        return ''

    _special_plate = None

    """
    Catch
    """

    def special_target(self, near=None):
        """
        Where the kibo is on this screenshot, by its own sign only.

        Args:
            near (tuple[int, int] | None): Where the word was read last

        Returns:
            tuple[tuple[int, int], str] | None: Screen point of its body and what tells it, None without a sign
        """
        image = self.device.image
        marker = marker_over_crosshair(image)
        if marker is None:
            markers = [marker for marker in special_markers(image) if not marker.side]
            marker = min(markers, key=lambda m: math.dist(m.point, CROSSHAIR)) if markers else None
        if marker is not None:
            # The rate covers the metres below the marker once it is locked
            metres = marker.distance or min(self.special_metres(), CATCH_METRES)
            below = min(max(MARKER_BODY / max(metres, 1), 30), 130)
            return (int(marker.point[0]), int(marker.point[1] + below)), 'marker'
        plate = read_special(image, near or AIM_WORD, reach=AIM_WORD_REACH)
        if plate is None:
            plates = special_plates(image)
            plate = min(plates, key=lambda p: math.dist(p.body, CROSSHAIR)) if plates else None
        if plate is None:
            return None
        self._special_word = plate.point
        return plate.body, 'plate'

    def special_aim(self):
        """
        starlink_aim() for a special kibo: the crosshair goes to its marker or the word SPECIAL on its plate, and the
        card flies only while one of them stands above the crosshair and the game shows a lock. Without a sign nothing
        is thrown: the lock can be on any kibo nearby (12-22: two 闪耀 cards went to others), and the rate tells
        nothing, a 闪耀 card has 100 % at a special one too.

        Returns:
            bool: If thrown

        Pages:
            in: star-link mode, the throw button not held
            out: star-link mode, the card thrown or the aim cancelled
        """
        hold = self.aim_hold()
        self.aim_last = self.aim_error = None
        self.aim_rate = 0.
        self.aim_how = ''
        self.aim_low_rate = False
        self.aim_offset = (0, 0)
        self._special_word = None
        thrown = False
        blind = unlocked = 0
        try:
            for _ in self.loop(timeout=AIM_SECONDS):
                if self.is_in_main():
                    logger.info('Knocked out of star-link mode')
                    break
                target = self.special_target(self._special_word)
                if target is None:
                    self._special_word = None
                    if self.is_target_locked():
                        # Leaves hide the plate and the marker in turns (12-22): held on the lock until one shows
                        continue
                    # Look around for it, nothing is thrown on the way
                    if blind >= len(AIM_LOOK):
                        logger.info('No sign of the special kibo in star-link mode, no throw')
                        break
                    hold.move(AIM_LOOK[blind], wait=300)
                    blind += 1
                    continue
                body, sign = target
                ex, ey = body[0] - CROSSHAIR[0], body[1] - CROSSHAIR[1]
                if abs(ex) <= AIM_NEAR[0] and abs(ey) <= AIM_NEAR[1]:
                    # The word took up to a second to read
                    self.device.screenshot()
                    if self.is_target_locked():
                        self.aim_how = f'special {sign}'
                        self.aim_rate = self.starlink_rate()
                        self.aim_error = (ex, ey) if (ex, ey) != (0, 0) else (1, 0)
                        self.aim_offset = hold.offset
                        thrown = True
                        break
                    unlocked += 1
                    if unlocked >= AIM_UNLOCKED:
                        logger.info('The special kibo is ahead, but the game does not lock it from here')
                        break
                    if max(abs(ex), abs(ey)) <= AIM_ON:
                        self.aim_nudge(hold)
                        continue
                x, y = hold.offset
                hold.move((x + round(ex / AIM_GAIN * 0.8), y + round(ey / AIM_GAIN_Y * 0.8)), wait=180)
        finally:
            if thrown:
                hold.release_moving(steps=SPECIAL_RELEASE_STEPS)
                self.special_frame('throw')
            else:
                self.aim_cancel(hold)
        if thrown:
            logger.info(f'Star-link throw ({self.aim_how}) at {hold.offset[0]:+d},{hold.offset[1]:+d}, '
                        f'rate {self.aim_rate}%')
        return thrown

    def starlink_aim(self, *args, **kwargs):
        if self._special_only:
            return self.special_aim()
        return super().starlink_aim(*args, **kwargs)

    def special_throw(self, throws=SHINY_THROWS, min_rate=0.):
        """
        Star-link at what is in the middle of the screen. Its own auto battle and kibo do not hit it.

        Returns:
            str: catch()
        """
        self.kibo_follower_away()
        extra = {}
        if self._special_only:
            # Its own aim. Not locked on to: that would take whatever stands nearest
            extra = {'use_plates': False}
        elif self._kibo_spot_has_aggro_bar():
            # Its plate gave way to an HP bar: it fights. Locking on is no attack
            self.field_tap(FIGHT_LOCKON)
            extra = {'sweep': wild_fly_sweep, 'use_plates': False}
        if self.is_auto_fighting():
            # A touch of the stick takes the control from native auto battle
            self.joystick_hold(dx=0, dy=40, duration=0.1)
        group = self.config.SpecialKibo
        return self.catch(card=CARD_ORDER[group.Card], reserve=group.CardReserve, throws=throws, min_rate=min_rate,
                          **extra)

    def special_gone(self):
        """
        Returns:
            bool: If neither the marker nor its plate shows, as long as no fight may hide it
        """
        quiet = Timer(FIGHT_HIDES + GONE_SECONDS).start()
        for _ in self.loop(timeout=30, skip_first=False):
            if not self.is_in_main():
                self.ui_additional()
                continue
            if special_markers(self.device.image) or special_plates(self.device.image):
                return False
            if self.is_special_hidden():
                quiet.reset()
            if quiet.reached():
                return True
        return False

    def special_step_back(self):
        """
        It fights at arm's length: a few metres away, where star-link opens and the lock holds, then face it again.
        Nothing is hit.
        """
        logger.info('Special kibo: step back from the fight')
        self.field_kibo_away()
        self.special_turn()

    def special_catch(self, marker, kind):
        """
        Throw at it as long as its marker or its plate is here, for SPECIAL_SECONDS and down to the cards kept back.

        Returns:
            str: 'caught', 'gone', 'no_card', 'box_full', 'left'
        """
        self._special_only = True
        try:
            return self._special_catch()
        finally:
            self._special_only = False

    def _special_catch(self):
        limit = Timer(SPECIAL_SECONDS).start()
        escapes = lost = unlocked = 0
        while not limit.reached():
            if self.hp_ratio() < ESCAPE_HP and self.is_hp_bar() and escapes < ESCAPES:
                escapes += 1
                self.special_escape()
                around, result = False, 'escape'
            else:
                result = self.special_throw(throws=SPECIAL_THROWS)
                logger.attr('SpecialCatch', f'{result}, {self.throws_log}')
                if result == 'caught':
                    # Only what stood under its sign was thrown at. Another species, or an unread one: the marker is
                    # looked for as long as a fight may hide it
                    self.special_frame('caught')
                    species = self.caught_kibo
                    names = (species.cn, species.jp) if species is not None else ()
                    same = any(name and name in self.special_name for name in names)
                    if self.special_sign(seconds=2. if same else FIGHT_HIDES + GONE_SECONDS) is None:
                        return 'caught'
                    logger.warning('A special kibo is still here: another one, or another kibo was caught')
                elif result in ('no_card', 'card_unreadable'):
                    return 'no_card'
                elif result == 'box_full':
                    return 'box_full'
                elif result == 'refused' or self.is_special_hidden():
                    self.special_step_back()
                # Nothing locked twice in a row: something is between
                unlocked = unlocked + 1 if result == 'none' else 0
                around = unlocked >= 2
                if around:
                    unlocked = 0
            if self.special_approach(around=around) is not None:
                lost = 0
                continue
            if self.special_gone():
                return 'gone'
            lost += 1
            if lost >= LOST_LOOKS:
                break
        return 'left'

    """
    珍迹
    """

    def rare_level(self):
        """
        Returns:
            int: Level on the plate read last, 0 if unreadable
        """
        if self._special_plate is None:
            return 0
        x, y = self._special_plate.icon
        text = Ocr((max(x - 50, 0), y - 9, x - 9, y + 9), name='OCR_PLATE_LEVEL').ocr_single_line(self.device.image)
        found = re.search(r'(\d{1,3})', text)
        return int(found.group(1)) if found else 0

    def rare_beatable(self):
        """
        Returns:
            bool: If the team may fight it: both levels known, the kibo's not above the team's by more than the margin
        """
        level = self.rare_level()
        self.config.GrowTeamLevel.update()
        team = int(self.config.GrowTeamLevel.Value or 0)
        logger.attr('RareLevel', f'kibo {level}, team {team}')
        return bool(level and team) and level <= team + RARE_LEVEL_MARGIN

    def rare_week_done(self):
        """
        Returns:
            bool: If this week's star-links of this species are used up, by the record of what APC caught
        """
        from datetime import datetime, timedelta

        from tasks.kibo.kibo import week_days_left
        from tasks.kibo.shiny import ShinyRecord
        from tasks.map.route.record import DAILY_RESET_HOUR, SERVER_TZ
        moment = datetime.now(SERVER_TZ) - timedelta(hours=DAILY_RESET_HOUR)
        monday = moment.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=7 - week_days_left())
        since = (monday + timedelta(hours=DAILY_RESET_HOUR)).timestamp()
        caught = [row for row in ShinyRecord.for_config(self.config).rows
                  if row['status'] == 'caught' and row['time'] >= since and self.special_name
                  and row['name'].endswith(self.special_name)]
        return len(caught) >= RARE_WEEK

    def rare_bar(self):
        """
        Returns:
            int | None: Width of the HP bar nearest to the middle of the screen, None without one
        """
        bars = enemy_bars(self.device.image)
        if not bars:
            return None
        return min(bars, key=lambda bar: abs(bar.center[0] - 640)).w

    def rare_hit(self, hits, full):
        """
        Single hits, each one measured: no skill, no ultimate, no kibo.

        Args:
            hits (int):
            full (int): Width of its bar before the first hit, 0 if not seen yet

        Returns:
            tuple[bool, int]: If more hits are safe, the width of the full bar
        """
        self.field_tap(FIGHT_LOCKON)
        for _ in range(hits):
            before = self.rare_bar()
            self.field_attack(taps=1)
            after = None
            for _ in self.loop(timeout=1.2):
                after = self.rare_bar()
                if after is not None and before is not None and after < before:
                    break
            if after is None:
                # It fled, died, or an effect hides the bar: nothing is hit without seeing what is left
                return False, full
            full = max(full, before or 0, after)
            took = (before - after) / full if before else 0.
            logger.info(f'[RareWeaken] bar {before} -> {after} of {full}, one hit took {took:.0%}')
            if took > RARE_HIT_SHARE or after / full <= RARE_LOW_SHARE:
                return False, full
        return True, full

    def rare_weaken_catch(self):
        """
        Catch a 珍迹 kibo: throw at full HP if the rate is high enough, else weaken it by single hits.

        Returns:
            str: 'caught', 'gone', 'no_card', 'box_full', 'left', 'special' if it or one nearby is a special kibo

        Pages:
            in: page_main, the kibo in front
            out: page_main
        """
        wanted = float(self.config.SpecialKibo.RareRate)
        limit = Timer(SPECIAL_SECONDS).start()
        misses = hits = failed = full = 0
        hit_more = True
        while not limit.reached():
            if self.special_marker(seconds=0.6) is not None:
                logger.warning('A special kibo is here: cards only')
                return 'special'
            if self.hp_ratio() < ESCAPE_HP and self.is_hp_bar():
                self.special_escape()
                return 'left'
            weaken = hit_more and hits < RARE_HITS_MAX
            result = self.special_throw(throws=1, min_rate=wanted if weaken and failed < RARE_FULL_THROWS else 0.)
            thrown = len(self.throws_log)
            logger.attr('RareCatch', f'{result}, {self.throws_log}, hits {hits}')
            if result == 'caught':
                self.special_frame('caught')
                return 'caught'
            if result in ('no_card', 'card_unreadable'):
                return 'no_card'
            if result == 'box_full':
                return 'box_full'
            if thrown:
                # What a throw that failed does is not known yet: it stays, fights or flees
                failed += 1
                misses = 0
                self.special_frame('rare_failed')
                logger.info(f'[RareCatch] after a failed throw: bar {self.rare_bar()}, '
                            f'plate {self.special_read_name()!r}')
            elif result != 'low_rate':
                misses += 1
                if misses >= 3:
                    return 'gone' if self.rare_bar() is None and not self.special_read_name() else 'left'
                self.boss_lock_camera()
                continue
            if weaken and (result == 'low_rate' or failed >= RARE_FULL_THROWS):
                hit_more, full = self.rare_hit(RARE_HITS, full)
                hits += RARE_HITS
        return 'left'

    """
    Entry
    """

    def special_wait(self, kind):
        self.special_report('seen', kind, 'APC 已停下，等你上线处理')
        raise RequestHumanTakeover('附近有特殊奇波，按设置停下等玩家处理 / Special kibo near, stopped for the player')

    def special_run(self, sight=None):
        """
        React to a special kibo near.

        Args:
            sight (SpecialSight | None): What the walk or the fight saw

        Returns:
            str: 'caught', 'gone' if it is not here any more, 'left'

        Raises:
            RequestHumanTakeover: If the player chose to be waited for

        Pages:
            in: page_main
            out: page_main, on foot
        """
        logger.hr('Special kibo', level=1)
        self._special_plate = None
        self._special_at = None
        self._special_side = 0
        self.special_name = ''
        self.special_place = ''
        self.special_shot = self.special_frame('marker')
        every = {special_reaction(self.config, kind) for kind in ('OffColor', 'Flash', 'StarColor')}
        if every == {'notify'}:
            self.special_face()
            place = f'它在{self.special_place}。' if self.special_place else ''
            self.special_report('seen', '', f'{place}只提醒，没有靠近，也没有攻击')
            return 'left'
        if every == {'wait'}:
            self.special_wait('')
        try:
            marker = self.special_approach(sight.position if sight is not None else None)
            if marker is None:
                self.special_report('left', '', f'它在{self.special_place}，走不过去，没有抓到'
                                    if self.special_place else '标记出现过，走过去没有找到')
                return 'left'
            self.special_name = self.special_read_name(marker)
            kind = special_kind(self.special_name)
            self.special_shot = self.special_frame(kind.lower() or 'unread') or self.special_shot
            logger.attr('SpecialKibo', f'{kind or "?"} {self.special_name!r}')
            reaction = special_reaction(self.config, kind)
            if reaction == 'wait':
                self.special_wait(kind)
            if reaction != 'catch':
                self.special_report('seen', kind, '只提醒，没有攻击')
                return 'left'
            self.special_report('seen', kind, '正在用星结卡抓，绝不攻击')
            result = self.special_catch(marker, kind)
            return self.special_result(result, kind)
        finally:
            self.special_end()

    def rare_run(self, position):
        """
        React to a 珍迹 kibo known near (its mark on the big map).

        Returns:
            str: As special_run()
        """
        logger.hr('珍迹奇波', level=1)
        self._special_plate = None
        reaction = special_reaction(self.config, RARE)
        if reaction == 'wait':
            self.special_wait(RARE)
        if reaction != 'weaken':
            self.special_report('seen', RARE, '只提醒，没有靠近，也没有攻击')
            return 'left'
        try:
            self.goto(Waypoint(position, threshold=8., timeout=60))
            # Another special kibo within reach comes first, and nothing is hit next to it
            marker = self.special_marker()
            if marker is None and self.mount_set(True):
                marker = self.special_marker(seconds=4)
                self.ensure_on_foot()
            if marker is None and not self.special_gone():
                marker = self.special_marker()
                if marker is None:
                    self.special_report('left', RARE, '附近一直在战斗，看不清有没有特殊奇波标记，没有动手')
                    return 'left'
            if marker is not None:
                return self.special_run()
            bearing = self.kibo_look()
            self.special_name = self.special_read_name() if bearing is not None else ''
            if special_kind(self.special_name, marker=False) != RARE:
                logger.info(f'No 珍迹 kibo in sight here: {self.special_name!r}')
                self.special_report('left', RARE, '走到标记处没有认出它，没有攻击')
                return 'left'
            self.special_shot = self.special_frame('rare')
            if self.rare_week_done():
                self.special_report('left', RARE, '这周的两只已经抓完了，没有动手')
                return 'left'
            if not self.rare_beatable():
                self.special_report('left', RARE, '队伍等级不够或读不出等级，没有动手')
                return 'left'
            self.special_report('seen', RARE, '正在抓：成功率够就直接星结，不够才先打残')
            self.kibo_approach(bearing, far=False)
            result = self.rare_weaken_catch()
            if result == 'special':
                return self.special_run()
            return self.special_result(result, RARE)
        finally:
            self.special_end()

    def special_result(self, result, kind):
        actions = {
            'caught': '已用星结卡抓到',
            'gone': '它不见了，没有抓到',
            'no_card': '星结卡用到保留数量了，没有抓到，它可能还在原地',
            'box_full': '奇波小屋满了，没有抓到，它可能还在原地',
            'left': '试了很多次没有抓到，它可能还在原地',
        }
        if result == 'caught' and self.caught_name:
            # Its showcase tells the kind, 「星彩棕木鹿」; the plate of one that fights has no name
            self.special_name = self.caught_name
            kind = kind or special_kind(self.caught_name)
        self.special_report('caught' if result == 'caught' else 'left', kind, actions[result])
        return result if result in ('caught', 'gone') else 'left'

    def special_end(self):
        self.kibo_card_stock().save()
        if self.kibo_follower_was_out and self.is_in_main():
            self.follower_set(True)
