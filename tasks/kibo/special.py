"""
What every task of the open world does about a special kibo (异色 / 闪光 / 星彩, 珍迹): the look for its marker on the
world HUD (tasks/kibo/marker.py) on every walk and in every fight, and the player's reaction to it, the settings
SpecialKibo.OffColor / Flash / StarColor / Rare. World has SpecialWatch, so no task needs anything of its own:

    walk    World.world_hud_interrupts() -> is_special_marker stops the walk, handle_special_marker() reacts, the
            walk goes on. Seen for one look only, it is looked for again from the mount first
    fight   FieldWorldGuard.field_special_kibo() -> field_fight() lets go of every button and reacts

The reaction runs in SpecialKiboCatch (tasks/kibo/special_catch.py), a task object of its own on the same device.

A special kibo is never attacked. The one exception is a 珍迹 kibo without any tag or marker when the player chose
`weaken` for it.
"""
import math
import time
from contextlib import contextmanager
from dataclasses import dataclass

from alasio.base.timer import Timer
from alasio.logger import logger

from module.base.words import has_any_word
from tasks.kibo.marker import SpecialMarker, marker_bearing, marker_turn, minimap_special, special_markers
from tasks.kibo.special_plate import SpecialPlate, special_fight_plates, special_plates

# Seconds between two looks on the frames of a walk or a fight (~50 ms each); a hit is looked at again on the next
# frame, two in a row count
LOOK_INTERVAL = 1.
LOOK_CONFIRM = 2
# A fight hides the marker, the word SPECIAL above the HP bar tells it then (tasks/kibo/special_plate.py). Without a
# bar in sight the whole screen is looked at for it, at most every so many seconds
PLATE_INTERVAL = 3.
# A special kibo that was left (the player's setting, no card, out of reach): its marker is not followed again within
# this many metres for this many seconds
LEFT_METRES = 50.
LEFT_SECONDS = 1800
# Two readings of the same marker, px
SAME_MARKER = 160
# Seen on one look only (12-24 08:03: twice at 115 m while she got on the mount, she rode past): the place is looked at
# again from the mount, the first one near it in LEFT_SECONDS. No fight is started near it for this many seconds
ONCE_SECONDS = 300
# Farther than this from where she saw it she was taken elsewhere, metres
ONCE_METRES = 150.
# So many looks from the mount in LEFT_SECONDS that found nothing: the next ones are only written down. Something else
# looks like the marker then (none did in 22 h of logs up to 12-24)
ONCE_CHECKS = 3
# A fight hides the marker, it comes back about 5 s after it (recordings of 12-20): seconds without a sign of a fight
# before its absence tells anything
FIGHT_HIDES = 6.
# The look for a special kibo before a fight (special_clear_scan): the game searches 100 m around when the character
# gets on a mount. Seconds watched after it, and how long and how far from there the result counts. Less than the 35 m
# of the marker on foot
CLEAR_WATCH = 4.
CLEAR_FRAMES = 5
CLEAR_SECONDS = 90
CLEAR_METRES = 30.

# A 珍迹 kibo of the census (its mark on the big map, tasks/stroll/census.py) this close to a walk is gone to, metres,
# if it was seen since this many seconds, looked up every so often
RARE_METRES = 80.
RARE_AGE = 2 * 86400
RARE_INTERVAL = 5.

# Seconds without a sign of a fight or a special kibo before the follower kibo comes out
FOLLOWER_QUIET = 1.
# Not empty while the follower kibo was to come out and stays away, for every task object like _LEFT
_FOLLOWER_DUE = []

# Kinds, the settings of the same name, and the reactions
OFF_COLOR, FLASH, STAR_COLOR, RARE = 'OffColor', 'Flash', 'StarColor', 'Rare'
KIND_CN = {OFF_COLOR: '异色', FLASH: '闪光', STAR_COLOR: '星彩', RARE: '珍迹', '': '特殊'}
# KiboSpecies ids of the 珍迹 kibo of the open world, pet.petrare 9: 星云伊欧, 绒心布里尼
RARE_SPECIES = frozenset({500220, 500313})

# (plane, x, z, time) of the special kibo that were left, for all tasks of the process
_LEFT = []
# The same of the signs seen for one look only
_ONCE = []
# When a look from the mount for one of these found nothing, time.time()
_ONCE_EMPTY = []


@dataclass
class SpecialSight:
    # Or its plate (SpecialPlate), None if only the minimap shows it
    marker: SpecialMarker | None
    plane: int
    # The player and the camera when it was seen, None if unknown
    here: tuple
    camera: float
    # Left a while ago (the player's setting, no card, out of reach): nothing is attacked, it is not followed again
    left: bool = False
    # Its place on the minimap, world (x, z), if it was seen there
    on_minimap: tuple = None
    # On its rim: only the direction is known, the kibo may be farther
    on_rim: bool = False

    @property
    def position(self):
        """
        Returns:
            tuple[float, float] | None: Where the kibo is, world (x, z): the distance along the bearing of the marker.
                None if the position is unknown or the marker points off screen
        """
        if self.marker is None:
            return self.on_minimap
        if self.here is None or self.camera is None or not self.marker.distance or self.marker.side:
            return None
        bearing = math.radians(marker_bearing(self.marker, self.camera))
        return (self.here[0] + self.marker.distance * math.sin(bearing),
                self.here[1] + self.marker.distance * math.cos(bearing))

    @property
    def about(self):
        """
        Returns:
            tuple[float, float] | None: `position`, for a marker at the edge of the screen its distance to that side
        """
        if self.position is not None or self.marker is None or not self.marker.distance \
                or self.here is None or self.camera is None:
            return self.position
        bearing = math.radians(self.camera + marker_turn(self.marker))
        return (self.here[0] + self.marker.distance * math.sin(bearing),
                self.here[1] + self.marker.distance * math.cos(bearing))


COMPASS = ('北', '东北', '东', '东南', '南', '西南', '西', '西北')
COMPASS_EN = ('north', 'north-east', 'east', 'south-east', 'south', 'south-west', 'west', 'north-west')


def special_where(metres, bearing, high=False, height=0.):
    """
    Args:
        metres (float): 0 if unread
        bearing (float): World bearing of the kibo, degrees
        high (bool): If it is above the picture
        height (float): Metres it is above her, negative below, 0 if unknown

    Returns:
        tuple[str, str]: For the player, 「东北方向 44 米，在高处」 and '44 m to the north-east, high up'
    """
    side = round(bearing / 45) % 8
    zh, en = f'{COMPASS[side]}方向', f'to the {COMPASS_EN[side]}'
    if metres:
        zh, en = f'{zh} {metres:.0f} 米', f'{metres:.0f} m {en}'
    if height:
        zh, en = (f'{zh}，{"高" if height > 0 else "低"} {abs(height):.0f} 米左右',
                  f'{en}, about {abs(height):.0f} m {"up" if height > 0 else "down"}')
    elif high:
        zh, en = f'{zh}，在高处', f'{en}, high up'
    return zh, en


def special_kind(name, marker=True):
    """
    Args:
        name (str): Name read off its plate, '' if unreadable
        marker (bool): If the marker shows for it

    Returns:
        str: Kind, the rarer half of a double one; '' if nothing tells
    """
    if has_any_word(name or '', '星彩'):
        return STAR_COLOR
    if has_any_word(name or '', '闪光'):
        return FLASH
    if has_any_word(name or '', '异色'):
        return OFF_COLOR
    if marker:
        # With the marker and without a tag in its name: 闪光. Read clean, 「显影松野厕」 was a 星彩松野鹿 (live 12-23)
        return FLASH if is_species_name(name) else ''
    return RARE if is_rare_name(name) else ''


def is_species_name(name):
    """
    Returns:
        bool: If it is the plain name of a species and nothing else, CN or JP
    """
    from tasks.kibo.keywords import KiboSpecies
    return bool(name) and any(name in (species.cn, species.jp) for species in KiboSpecies.instances.values())


def is_rare_name(name):
    """
    Returns:
        bool: If it is the plain name of a 珍迹 kibo, CN or JP
    """
    from tasks.kibo.keywords import KiboSpecies
    names = [n for i in RARE_SPECIES for n in (KiboSpecies.instances[i].cn, KiboSpecies.instances[i].jp) if n]
    return bool(name) and any(n in name for n in names)


def species_cut(name):
    """
    Args:
        name (str): Read off a plate, with a part of the plate next to it at times: 「闪光乐乐蛙乐乐」 (12-22)

    Returns:
        str: Up to the end of the species in it, the longest one; as it is without one
    """
    from tasks.kibo.keywords import KiboSpecies
    known = [n for species in KiboSpecies.instances.values() for n in (species.cn, species.jp) if n and n in name]
    if not known:
        return name
    species = max(known, key=len)
    return name[:name.index(species) + len(species)]


def special_reaction(config, kind):
    """
    Args:
        kind (str): '' if it could not be told

    Returns:
        str: 'catch', 'notify', 'wait', and 'weaken' for a 珍迹 kibo. A kind that could not be told: what the player
            chose if it is the same for the three tagged ones, else 'notify'
    """
    group = getattr(config, 'SpecialKibo', None)
    if kind == RARE:
        return getattr(group, RARE, 'notify')
    if kind:
        return getattr(group, kind, 'catch')
    chosen = {getattr(group, k, 'catch') for k in (OFF_COLOR, FLASH, STAR_COLOR)}
    return chosen.pop() if len(chosen) == 1 else 'notify'


def special_left_add(plane, position, now=None, rows=None):
    if plane and position is not None:
        rows = _LEFT if rows is None else rows
        rows.append((int(plane), float(position[0]), float(position[1]), time.time() if now is None else now))


def is_special_left(plane, position, now=None, rows=None):
    """
    Args:
        rows (list): _LEFT or _ONCE

    Returns:
        bool: If a special kibo near this position was left (or seen once) a while ago
    """
    now = time.time() if now is None else now
    rows = _LEFT if rows is None else rows
    rows[:] = [row for row in rows if now - row[3] < LEFT_SECONDS]
    return position is not None and any(
        row[0] == plane and math.dist(row[1:3], position) <= LEFT_METRES for row in rows)


class SpecialWatch:
    """
    Mixin of World: the look for the marker, and the reaction.
    """
    # False for a task object that must not be interrupted by it
    SPECIAL_WATCH = True
    # The walks of route_walk() run the handler of what stopped them, a goto() of its own would only end
    _special_armed = False
    # Hits in a row, the last one, the time of the last look
    _special_hits = 0
    _special_last = None
    _special_time = 0.
    _special_plate_time = 0.
    # The first of these hits, (SpecialSight, screenshot)
    _special_first = None
    # The SpecialSight that was confirmed
    special_sight = None
    # The one seen for one look only and not looked at again yet, and when, time.time()
    special_once = None
    _special_once_at = 0.
    # (time, plane, position) of the last mount scan without a marker
    _special_clear = None
    # When the last fight ended, time.time(): the marker is hidden for FIGHT_HIDES more
    _special_fight_at = 0.

    """
    The own follower kibo: it fights what is near, a special kibo too (live 12-23, called out beside a 星彩松野鹿)
    """

    def follower_set(self, out):
        """
        NavState.follower_set(), the one way the follower comes out: not in a fight, and not near a special kibo. Then
        it stays away until the next teleport.

        Returns:
            bool: If the button shows the state

        Pages:
            in: page_main
        """
        _FOLLOWER_DUE[:] = []
        if out and not self.follower_may_come():
            logger.warning('出战奇波先不放出来：附近有战斗或特殊奇波 / '
                           'The follower kibo stays away: a fight or a special kibo is near')
            if self.follower_state() == 'out':
                super().follower_set(False)
            self.follower_later()
            return False
        return super().follower_set(out)

    @staticmethod
    def follower_later():
        """The follower kibo stays away here, it comes out after the next teleport"""
        _FOLLOWER_DUE[:] = [True]

    @staticmethod
    def follower_due_take():
        """
        A task that puts the follower kibo away for itself and brings it back at its end takes over what is due.

        Returns:
            bool: If it was to come out after the next teleport
        """
        due = bool(_FOLLOWER_DUE)
        _FOLLOWER_DUE.clear()
        return due

    def follower_may_come(self):
        """
        Returns:
            bool: If two looks show neither a fight nor a special kibo. Up to FIGHT_HIDES after a fight, which hides
                the marker

        Pages:
            in: page_main
        """
        quiet = Timer(max(FOLLOWER_QUIET, FIGHT_HIDES - (time.time() - self._special_fight_at)), count=1).start()
        for _ in self.loop(timeout=FIGHT_HIDES * 2, skip_first=False):
            if not self.is_in_main():
                continue
            if self.is_special_hidden() or self.is_special_here():
                return False
            if quiet.reached():
                return True
        return False

    def is_special_here(self):
        """
        Returns:
            bool: If a special kibo is near: its marker, its figure on the minimap or its plate on this screenshot, one
                that was left near here, one seen for one look and not looked at again, or one the big map showed
        """
        from tasks.combat.field import SPECIAL_KIBO_AGE, SPECIAL_KIBO_METRES
        from tasks.stroll.census import special_kibo_near
        image = self.device.image
        if special_markers(image) or minimap_special(image) is not None or special_plates(image):
            return True
        if self.is_special_once():
            return True
        plane, here = self.minimap.plane, self.minimap.position
        if not plane or here is None:
            return False
        return is_special_left(plane, here) or special_kibo_near(
            self.config, plane, here, metres=SPECIAL_KIBO_METRES, since=time.time() - SPECIAL_KIBO_AGE) is not None

    def teleport(self, teleport):
        from tasks.map.keywords import Teleport
        arrived = super().teleport(teleport)
        if arrived and _FOLLOWER_DUE:
            # The place of the landing is looked up, the caller sets it only after this
            teleport = Teleport.find(teleport)
            self.map_init(teleport.arrival_plane, teleport.landing)
            self.follower_set(True)
        return arrived
    _rare_time = 0.
    _rare_position = None

    @contextmanager
    def special_watch_off(self):
        """
        No look for the marker inside, e.g. a timed challenge that a detour would fail
        """
        previous = self.SPECIAL_WATCH
        self.SPECIAL_WATCH = False
        try:
            yield
        finally:
            self.SPECIAL_WATCH = previous

    def _special_plate_look(self):
        """
        Returns:
            list[SpecialPlate]: Plates with the word SPECIAL, in a fight and close by no marker shows
        """
        from tasks.combat.enemy import enemy_bars
        image = self.device.image
        bars = enemy_bars(image)
        if bars:
            return special_fight_plates(image, bars)
        now = time.time()
        if not self._special_hits and now - self._special_plate_time < PLATE_INTERVAL:
            return []
        self._special_plate_time = now
        return special_plates(image)

    def special_look(self, interval=LOOK_INTERVAL, fight=False):
        """
        Look for the marker on this screenshot, at most every `interval` seconds.

        Args:
            interval (float):
            fight (bool): Look for the word SPECIAL too, which stands above it in a fight and close by

        Returns:
            SpecialSight | None: On the second frame in a row with the marker

        Pages:
            in: page_main
        """
        if not self.SPECIAL_WATCH or self.device.image is None:
            return None
        now = time.time()
        if not self._special_hits and now - self._special_time < interval:
            return None
        self._special_time = now
        markers = special_markers(self.device.image)
        if not markers and fight:
            markers = self._special_plate_look()
        small = None if markers else minimap_special(self.device.image)
        if small is not None:
            markers = [small]
        if not markers:
            if self._special_hits:
                self._special_seen_once()
            self._special_hits, self._special_last, self._special_first = 0, None, None
            return None
        marker = markers[0]
        last = self._special_last
        same = last is not None and any(math.dist(last.point, m.point) <= SAME_MARKER for m in markers)
        self._special_hits = self._special_hits + 1 if same else 1
        self._special_last = marker
        if self._special_first is None:
            self._special_first = self.special_sight_of(marker, on_minimap=small is not None), self.device.image
        if self._special_hits < LOOK_CONFIRM:
            return None
        self._special_hits, self._special_last, self._special_first = 0, None, None
        self._special_clear = self.special_once = None
        _ONCE_EMPTY.clear()
        self.special_sight = sight = self.special_sight_of(marker, on_minimap=small is not None)
        logger.warning(f'附近有特殊奇波 / Special kibo near: {marker} on {sight.plane} from {sight.here}')
        return sight

    def special_sight_of(self, marker, on_minimap=False):
        """
        Args:
            marker (SpecialMarker | SpecialPlate | MinimapSpecial): Seen now
            on_minimap (bool): If it is its figure on the minimap

        Returns:
            SpecialSight:
        """
        from tasks.story.marker import star_world
        plane, here = self.minimap.plane, self.minimap.position
        camera = getattr(getattr(self.minimap, 'result', None), 'camera', None)
        sight = SpecialSight(marker=None if on_minimap else marker, plane=plane, here=here,
                             camera=camera if camera is not None else self.map_camera,
                             on_minimap=star_world(self.minimap, marker) if on_minimap else None,
                             on_rim=on_minimap and marker.on_rim)
        # Its own place counts too: from the mount it shows beyond LEFT_METRES
        sight.left = is_special_left(plane, here) or is_special_left(plane, sight.position)
        return sight

    def _special_seen_once(self):
        """
        A sign that was gone on the next look is no special kibo yet, but it is written down, and the walk looks again
        from the mount (is_special_marker). A plate shows only close by, where the marker or the plate shows again.
        """
        from tasks.combat.boss_catch import mask_and_save_boss_screenshot
        sight, image = self._special_first
        place = sight.about or sight.here
        known = sight.left or is_special_left(sight.plane, place, rows=_ONCE)
        plate = isinstance(sight.marker, SpecialPlate)
        _ONCE_EMPTY[:] = [at for at in _ONCE_EMPTY if time.time() - at < LEFT_SECONDS]
        often = len(_ONCE_EMPTY) >= ONCE_CHECKS
        then = ('已经看过这里 / looked at before' if known else '不是标志 / a plate, not followed' if plate else
                f'前 {ONCE_CHECKS} 次都没再看到 / the last {ONCE_CHECKS} looks found nothing' if often else
                '稍后上坐骑再看一次 / looked at again from the mount')
        logger.warning(f'特殊奇波的标志只看到一眼，先不算 / Special kibo seen on one look only, gone on the next: '
                       f'{sight.marker or "minimap"} on {sight.plane} from {sight.here}, about {place}; {then}')
        if known:
            return
        mask_and_save_boss_screenshot(image, prefix='special_once')
        special_left_add(sight.plane, place, rows=_ONCE)
        if not plate and not often:
            self.special_once, self._special_once_at = sight, time.time()
            # Only the newer one is kept: a confirmed one that was left stays here, nobody takes it
            self.special_sight = None

    def special_look_now(self):
        """
        special_look() for a fight: seen once, the second look is at once, not after the next hits

        Returns:
            SpecialSight | None:

        Pages:
            in: page_main
        """
        sight = self.special_look(fight=True)
        if sight is None and self._special_hits:
            self.device.screenshot()
            sight = self.special_look(interval=0., fight=True)
        return sight

    def special_after_fight(self, timeout=20.):
        """
        Look for the marker where a fight just ended, until it had the time to show again (FIGHT_HIDES). The boss farm
        of 12-20 went on under one for over an hour.

        Returns:
            SpecialSight | None: None also if a fight hid it all the time

        Pages:
            in: page_main
        """
        if not self.SPECIAL_WATCH:
            return None
        quiet = Timer(FIGHT_HIDES).start()
        for _ in self.loop(timeout=timeout):
            if not self.is_in_main():
                continue
            if self.is_special_hidden():
                quiet.reset()
                continue
            # Its plate too: within about 12 m no marker shows
            sight = self.special_look(interval=0., fight=True)
            if sight is not None:
                return sight
            if quiet.reached() and not self._special_hits:
                once, here = self.special_once, self.minimap.position
                if once is not None and None not in (once.about, here) and math.dist(once.about, here) <= CLEAR_METRES:
                    logger.info('Special kibo seen on one look only: not here, looked at after the fight')
                    self.special_once = None
                return None
        logger.info('No look for a special kibo, the fight goes on')
        return None

    def is_special_hidden(self):
        """
        Returns:
            bool: If a fight hides the marker now: an enemy's bar, native auto battle or the combo counter
        """
        from tasks.combat import enemy
        is_combo = getattr(self, 'is_combo', None)
        return bool(enemy.enemy_bars(self.device.image) or self.is_field_combat() or (is_combo and is_combo()))

    def is_special_marker(self):
        """
        The check of the walks (World.world_hud_interrupts)

        Returns:
            bool: On a confirmed one, and on one seen for one look only, for another look
        """
        if not self._special_armed:
            return False
        sight = self.special_look()
        if sight is not None:
            return not sight.left
        return self.SPECIAL_WATCH and not self._special_hits and not self.nav_flying and self.is_special_once()

    def is_special_once(self):
        """
        Returns:
            bool: If a sign seen for one look only waits for another look, near here
        """
        once, here = self.special_once, self.minimap.position
        if once is None:
            return False
        away = math.dist(once.here, here) if None not in (once.here, here) else 0.
        seconds = time.time() - self._special_once_at
        if once.plane == self.minimap.plane and away <= ONCE_METRES and seconds < ONCE_SECONDS:
            return True
        logger.warning(f'Special kibo seen on one look only: not looked at again, {away:.0f} m away on '
                       f'{self.minimap.plane} after {seconds:.0f} s')
        self.special_once = None
        return False

    def is_rare_kibo(self):
        """
        The check of the walks for a 珍迹 kibo the big map showed near, only where the player wants more than a message
        (the message goes out when the big map shows it)

        Returns:
            bool:
        """
        now = time.time()
        if not (self._special_armed and self.SPECIAL_WATCH) or now - self._rare_time < RARE_INTERVAL:
            return False
        self._rare_time = now
        plane, here = self.minimap.plane, self.minimap.position
        if special_reaction(self.config, RARE) == 'notify' or not plane or here is None:
            return False
        from module.config.config_file import ConfigFile
        from tasks.kibo.rare_record import RareRecord
        from tasks.stroll.census import Census
        # Its mark on the census stays for two days, also of one that was caught or tried often enough
        if RareRecord.for_config(self.config).is_over(plane):
            return False
        row = Census(ConfigFile(self.config, 'census')).near(plane, here, ('rare_kibo',), RARE_METRES,
                                                             since=now - RARE_AGE)
        if row is None or is_special_left(plane, row[1:3], now=now):
            return False
        self._rare_position = (row[1], row[2])
        logger.warning(f'附近有珍迹奇波 / 珍迹 kibo near: {self._rare_position} on {plane}')
        return True

    def handle_rare_kibo(self):
        """
        Returns:
            bool: If it is caught or gone

        Pages:
            in: page_main
            out: page_main, on foot
        """
        position, self._rare_position = self._rare_position, None
        result = self._special_react(lambda catcher: catcher.rare_run(position))
        # Caught or not, its mark on the census stays for two days
        special_left_add(self.minimap.plane, position)
        return result in ('caught', 'gone')

    def _special_react(self, run):
        """
        Args:
            run (callable): run(SpecialKiboCatch) -> result

        Returns:
            str: Its result
        """
        from tasks.kibo.special_catch import SpecialKiboCatch
        catcher = SpecialKiboCatch(self.config, device=self.device)
        # The same tracker and stick: the walk of this task goes on from where the catch ended
        for name in ('minimap', 'joystick'):
            catcher.__dict__[name] = getattr(self, name)
        catcher.map_camera = self.map_camera
        result = run(catcher)
        self.nav_riding = self.nav_flying = False
        self.map_camera = None
        self.device.screenshot()
        return result

    def handle_special_marker(self):
        """
        React to the special kibo special_look() saw, as the player set it. Nothing is attacked. One seen for one look
        only is looked for again first (SpecialKiboCatch.special_check).

        Returns:
            bool: If it is gone: caught, or no longer here. False if it was left where it is

        Pages:
            in: page_main
            out: page_main, on foot
        """
        sight, self.special_sight = self.special_sight, None
        once, self.special_once = self.special_once, None
        if sight is not None and sight.left:
            return False
        if sight is None and once is not None:
            sight = self._special_react(lambda catcher: catcher.special_check(once))
            if sight is None:
                _ONCE_EMPTY.append(time.time())
                return True
            _ONCE_EMPTY.clear()
            if sight.left:
                return False
        result = self._special_react(lambda catcher: catcher.special_run(sight))
        if result in ('caught', 'gone'):
            return True
        special_left_add(self.minimap.plane, (sight.position if sight is not None else None) or self.minimap.position)
        return False

    def special_clear_scan(self):
        """
        Look whether a special kibo is near: get on the mount, which makes the game search 100 m around [players'
        guides, not seen by us], and watch for the marker. False in a fight, which hides it, and where the mount does
        not come.

        It counts for CLEAR_SECONDS and CLEAR_METRES. It tells nothing about a boss, a 珍迹 kibo, or what comes during
        the fight.

        Returns:
            bool: If no marker showed

        Pages:
            in: page_main
            out: page_main, on foot
        """
        if self.is_special_clear():
            return True
        if not self.SPECIAL_WATCH or not self.is_in_main() or self.is_field_combat() or not self.nav_mount_allowed():
            return False
        if self.is_mounted():
            self.mount_set(False)
        if not self.mount_set(True):
            return False
        seen, frames = None, 0
        quiet = Timer(FIGHT_HIDES).start()
        for _ in self.loop(timeout=CLEAR_WATCH + FIGHT_HIDES):
            if self.is_in_main():
                if self.is_special_hidden():
                    break
                frames += 1
                seen = seen or self.special_look(interval=0., fight=True) or self.is_special_once()
            if seen or quiet.reached() and frames >= CLEAR_FRAMES:
                break
        self.ensure_on_foot()
        if seen or not quiet.reached() or frames < CLEAR_FRAMES:
            return False
        self._special_clear = (time.time(), self.minimap.plane, self.minimap.position)
        logger.info('No special kibo within reach of the mount scan')
        return True

    def is_special_clear(self):
        """
        Returns:
            bool: If a scan close by a moment ago saw no special kibo
        """
        if self._special_clear is None:
            return False
        at, plane, position = self._special_clear
        here = self.minimap.position
        return (time.time() - at <= CLEAR_SECONDS and plane == self.minimap.plane and position is not None
                and here is not None and math.dist(here, position) <= CLEAR_METRES)
