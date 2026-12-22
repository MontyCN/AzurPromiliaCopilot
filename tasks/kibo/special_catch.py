"""
The reaction to a special kibo nearby (SpecialWatch.handle_special_marker): walk to it by its marker, read its name,
do what the player chose for its kind.

catch       star-link with the best card allowed until it is caught, gone, or the cards kept back are reached. It is
            never attacked; the follower kibo is put away and native auto battle is held off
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
from tasks.kibo.catch import wild_fly_sweep
from tasks.kibo.farm import SHINY_THROWS
from tasks.kibo.kibo import KiboCatch
from tasks.kibo.marker import marker_bearing, marker_turn, special_markers
from tasks.kibo.plate import has_label, kibo_plates
from tasks.kibo.shiny import plate_name
from tasks.kibo.special import FIGHT_HIDES, KIND_CN, RARE, special_kind, special_reaction, special_where
from tasks.map.control.waypoint import Waypoint
from tasks.map.resource.resource import distance

# Star-link from this close, metres; farther only if there is no way closer (it reaches ~26 m)
CATCH_METRES = 10.
CATCH_REACH = 25.
# Seconds for one special kibo, walks between looks, throws that find nothing before it is left
SPECIAL_SECONDS = 420
APPROACH_STEPS = 8
CATCH_TRIES = 6
# Below this HP the character runs first, twice at most
ESCAPE_HP = 0.3
ESCAPES = 2
# Seconds without the marker after a catch: it was the special one
GONE_SECONDS = 2.5
# Throws at what fights while its marker is hidden, before it counts as gone
HIDDEN_TRIES = 3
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

    """
    Record
    """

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

    def special_approach(self, position=None):
        """
        Walk to the kibo until it is close and in the middle of the screen.

        Args:
            position (tuple[float, float] | None): Where it was estimated to be

        Returns:
            SpecialMarker | None: Its marker, None if it is not here (any more) or there is no way to it

        Pages:
            in: page_main
            out: page_main, on foot
        """
        self.ensure_on_foot()
        nearest = math.inf
        blocked = turns = 0
        sides = set()
        for _ in range(APPROACH_STEPS + 6):
            marker = self.special_marker()
            if marker is None:
                if position is not None:
                    self.goto(Waypoint(position, threshold=CATCH_METRES, timeout=40))
                    position = None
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
            result = self.minimap.update(self.device.image)
            here, camera = result.position or self.minimap.position, result.camera
            if camera is None:
                self.joystick.camera_turn(30)
                continue
            bearing = marker_bearing(marker, camera)
            metres = marker.distance or CATCH_METRES * 2
            self.special_place = special_where(marker.distance, bearing, high=marker.side == 'up')
            if metres <= CATCH_METRES or (blocked and metres <= CATCH_REACH):
                self.camera_set(bearing, threshold=8)
                return self.special_marker() or marker
            if blocked >= 2 or here is None:
                logger.warning(f'No way closer to the special kibo than {metres:.0f} m')
                return None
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

    def special_throw(self, throws=SHINY_THROWS, min_rate=0.):
        """
        Star-link at what is in the middle of the screen. Its own auto battle and kibo do not hit it.

        Returns:
            str: catch()
        """
        self.kibo_follower_away()
        extra = {}
        if self._kibo_spot_has_aggro_bar():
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
            bool: If no marker shows, as long as no fight may hide it
        """
        quiet = Timer(FIGHT_HIDES + GONE_SECONDS).start()
        for _ in self.loop(timeout=30, skip_first=False):
            if not self.is_in_main():
                self.ui_additional()
                continue
            if special_markers(self.device.image):
                return False
            if self.is_special_hidden():
                quiet.reset()
            if quiet.reached():
                return True
        return False

    def special_catch(self, marker, kind):
        """
        Returns:
            str: 'caught', 'gone', 'no_card', 'box_full', 'left'
        """
        limit = Timer(SPECIAL_SECONDS).start()
        misses = escapes = hidden = 0
        while not limit.reached() and misses < CATCH_TRIES:
            if self.hp_ratio() < ESCAPE_HP and self.is_hp_bar() and escapes < ESCAPES:
                escapes += 1
                self.special_escape()
                marker = self.special_approach()
                if marker is None:
                    return 'gone' if self.special_gone() else 'left'
                continue
            result = self.special_throw()
            logger.attr('SpecialCatch', result)
            if result == 'caught':
                self.special_frame('caught')
                if self.special_gone():
                    return 'caught'
                logger.warning('The marker is still here: another kibo was caught')
            elif result in ('no_card', 'card_unreadable'):
                return 'no_card'
            elif result == 'box_full':
                return 'box_full'
            else:
                misses += 1
            marker = self.special_approach()
            if marker is None:
                if self.is_special_hidden() and hidden < HIDDEN_TRIES:
                    # It fights: no marker shows, the card goes to what stands in the middle of the screen
                    hidden += 1
                    continue
                return 'gone' if self.special_gone() else 'left'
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
        self.special_report('caught' if result == 'caught' else 'left', kind, actions[result])
        return result if result in ('caught', 'gone') else 'left'

    def special_end(self):
        self.kibo_card_stock().save()
        if self.kibo_follower_was_out and self.is_in_main():
            self.follower_set(True)
