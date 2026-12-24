"""
The reaction to a special kibo nearby (SpecialWatch.handle_special_marker): walk to it by its marker, read its name,
do what the player chose for its kind.

catch       star-link with the best card allowed until it is caught, gone, or the cards kept back are reached. It is
            never attacked; the follower kibo is put away and native auto battle is held off. A card flies only while
            its marker or the word SPECIAL of its plate (tasks/kibo/special_plate.py) is above the crosshair
notify      one push message, the task goes on
wait        one push message, then APC stops for the player
weaken      珍迹 only (rare_run)

珍迹: 星云伊欧 and 绒心布里尼, at most one per map, new on Monday and Thursday, two star-links of each a week. The
client data gives a catch HP to bosses only, so star-link opens at any HP and a low HP only raises the rate. A defeated
kibo can not be linked [players' guides], it is lost until the next refresh. So the rate is read first, which hits
nothing, and only a low one is raised by single hits. A 珍迹 kibo can be a 异色 / 闪光 / 星彩 one as well (0.5 % of
them): any tag or marker means cards only.
It has signs of its own, which take turns like those of a special one: its marker with the 「?」 and the name on its
plate. The whole catch goes by them (_rare), so its ordinary neighbours are neither thrown at nor hit. Caught live
12-22: 星云伊欧 Lv.45, 78.5 % at full HP with a 闪耀 card.
"""
import math
import re
import time
from dataclasses import dataclass, replace

import numpy as np
from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from module.device.control import TouchBuilder
from module.exception import RequestHumanTakeover
from module.ocr.ocr import Ocr
from tasks.combat.enemy import enemy_bars
from tasks.combat.field import FIGHT_LOCKON
from tasks.explore.minigames.camp_labels import read_labels
from tasks.kibo.catch import AIM_GAIN, AIM_GAIN_Y, AIM_ON, CROSSHAIR, KNOCK_OUTS, AimStopped, wild_fly_sweep
from tasks.kibo.farm import SHINY_THROWS
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.keywords.rare_spot import RARE_SPOTS
from tasks.kibo.kibo import KiboCatch
from tasks.kibo.marker import (
    MARKER_RANGE, marker_bearing, marker_over_crosshair, marker_turn, minimap_special, rare_markers, special_markers)
from tasks.kibo.plate import PLATE_BODY, guard_plates, has_label, plate_scale
from tasks.kibo.rare_record import RareRecord
from tasks.kibo.shiny import PLATE_GLYPH_PX, PLATE_NAME_OFFSET, plate_name, plate_width
from tasks.kibo.special import (
    FIGHT_HIDES, KIND_CN, RARE, RARE_SPECIES, is_rare_name, special_kind, special_reaction, special_where,
    species_cut)
from tasks.kibo.special_plate import (
    WORD_REACH, read_special, special_fight_plates, special_plate_name, special_plates, track_special)
from tasks.map.control.camera_drag import TURN_SECONDS
from tasks.map.control.waypoint import Waypoint
from tasks.map.resource.resource import angle_diff, distance
from tasks.story.marker import star_world

# Star-link from this close, metres; farther only if there is no way closer (it reaches ~26 m)
CATCH_METRES = 10.
CATCH_REACH = 25.
# The marker goes out within about 12 m. This close to where it was seen last, its plate is looked for
CLOSE_METRES = 16.
# From another side, when something is between: metres from it, and the sides, degrees from where it was tried first
AROUND_METRES = 8.
AROUND_TURNS = (60, -60, 120, -120, 180)
# Seconds for a 珍迹 kibo (SpecialKibo.CatchMinutes for the others), walks between looks, throws between two looks at
# the HP, looks without a sign of it in a fight before it is left
RARE_SECONDS = 420
APPROACH_STEPS = 8
# Turns towards a marker off screen before it is taken as it is
APPROACH_TURNS = 6
# The same above or below the picture, where the walks tell more (CROSS_TURNS)
STEEP_TURNS = 2
# The distance of the marker counts the height too. Metres walked towards the kibo that tell the height from the way on
# the map (way_left), and metres of height from which it stands on another level
WAY_METRES = 5.
HEIGHT_METRES = 6.
# Above or below the picture the marker tells no direction to walk in: degrees from the camera's and metres of the
# walks for looks from three places, and how many looks before the last one count
CROSS_TURNS = (0, 90, 180)
CROSS_METRES = 12.
LOOKS_KEPT = 3
# The least spread of those places, metres
LOOKS_SPREAD = 4.
# Metres walked in the direction of a kibo on the rim of the minimap before the next look
RIM_METRES = 40.
SPECIAL_THROWS = 3
# Out of its reach: calm once nothing told of a fight for so long, given up after the limit
CALM_SECONDS = 5.
CALM_LIMIT = 40
LOST_LOOKS = 4
# Before star-link: turns towards its marker at the edge, and degrees to look around by if no sign shows
FRONT_TURNS = 3
FRONT_LOOKS = (55, -110)
# The aim at its own sign: seconds, px of its body from the crosshair, looks without a lock there, finger offsets that
# look for a sign out of the picture, and where the word is once it is locked. Its body is so many px x metres below
# the marker. The release while the finger moves, as the throw that caught the first one (12-22)
AIM_SECONDS = 25
AIM_NEAR = (45, 90)
AIM_UNLOCKED = 6
# Seconds of these looks at least, one where only the glow of the word is followed takes 0.3 s
AIM_UNLOCKED_SECONDS = 5.
# Seconds on a lock whose word can not be read, or with another kibo in front of it: then from another side
AIM_HIDDEN_SECONDS = 8.
# The level of its own plate from the word, in widths of the word: 0.34-0.50 right, 0.20-0.29 down on the frames seen,
# up to 1.0 right with its last letters hidden. The nearest plate of another one on that side stood at 1.8.
# The body below another plate: px of a plate of normal size to a side, and down
OWN_LEVEL = ((0.2, 1.2), (0.12, 0.45))
FRONT_BODY = (45, 15, 180)
FRONT_AREA = (440, 60, 840, 345)
AIM_LOOK = ((0, 0), (0, -25), (0, 25), (-40, 0), (40, 0))
AIM_WORD = (640, 275)
# Finger px that turn the view by a degree
AIM_DEGREE = 2.6
# The same for a marker above the picture, and how often
AIM_RISE = -40
AIM_RISES = 4
# Px of a drag on the world HUD that lifts the view for one, and how often on a way
LIFT_VIEW = 80
LIFTS = 2
AIM_WORD_REACH = (110, 85)
MARKER_BODY = 680.
SPECIAL_RELEASE_STEPS = 6
# Below this HP the character runs first, twice at most
ESCAPE_HP = 0.3
ESCAPES = 2
# Away from the fight with a special kibo: metres, directions from the kibo that are tried. In calm a card hit at 65 and
# 80 %, in the fight the plate was lost (live 12-23). Below this HP another member comes in, or the team is healed: two
# kibo took a member from 30 % to 4 % in 70 s
WITHDRAW_METRES = 40.
WITHDRAW_TURNS = (0, 90, -90)
# A long way back ends so far from it, out of reach of the own kibo
TRAVEL_METRES = 30.
# One seen for one look only: nothing from this close to its place on the mount, where the marker shows beyond 100 m,
# and it is not there
CHECK_METRES = 50.
# Walks at most, each after the first only if the one before brought her this much nearer
CHECK_WAYS = 3
CHECK_NEARER = 10.
# Its button is looked at so long until it can be read
FOLLOWER_SECONDS = 2
# The same for the place on the minimap
MINIMAP_SECONDS = 2
# The HUD after a throw
HUD_SECONDS = 3
REST_HP = 0.5
HEALED_HP = 0.9
# Seconds without the marker after a catch: it was the special one
GONE_SECONDS = 2.5
# Card colours thrown, best first, by SpecialKibo.Card
CARD_ORDER = {
    'best': ('gold', 'purple', 'blue'),
    'purple': ('purple', 'blue'),
    'blue': ('blue', 'green'),
}
# 珍迹: hits between two looks at the rate, hits at most, one hit that takes this share of its bar ends the hitting,
# and so does a bar this short: a critical hit of the Lv.80 team took 437 of about 9900 HP at Lv.35 (12-22). Levels it
# may be above the team
RARE_HITS = 2
RARE_HITS_MAX = 40
# A 珍迹 kibo that knocked her out KNOCK_OUTS times gets one more round once it is calm: two of a week, no other spot
RARE_ROUNDS = 2
RARE_HIT_SHARE = 0.20
RARE_LOW_SHARE = 0.35
RARE_LEVEL_MARGIN = 5
# Levels it may be below the team to be hit at all, cards only beyond: 35 is what the hit above was worked out for
# (4-11 % of a Lv.45 one, whose HP is an estimate). Nothing tells beforehand what a first hit takes
RARE_LEVEL_BELOW = 35
# Seconds after a tap in which its parts land (0.5-1.3 s, 12-22), then without a change of the bar, and at most
RARE_HIT_SECONDS = 1.5
RARE_SETTLE_SECONDS = 0.6
RARE_SETTLE_LIMIT = 5.
# Star-links of each 珍迹 species a week
RARE_WEEK = 2
# A mark this close to a place of the data is its kibo, metres
RARE_SPOT_METRES = 60.
# Luma of the letters of its name, and the widest gap between two of them, px
RARE_NAME_WHITE = 130
RARE_NAME_GAP = 6
# Metres its plate is taken for, it shows from about 15 on
RARE_PLATE_METRES = 10
# Seconds for its plate, whose turn may be the marker's, seconds of looks that prove it alone, over which every marker
# and plate has its turn, and px from the middle of what is hit
RARE_PLATE_SECONDS = 6.
RARE_ALONE_SECONDS = 2.
RARE_HIT_REACH = 200
# Metres for a hit after one that reached nothing
RARE_HIT_METRES = 4.
# The level above an HP bar, from its upper left corner, px
RARE_BAR_LEVEL = (-2, -21, 62, -2)
# Where that level ends, as a share of the full bar from its left end: 0.44-0.48 on bars of 88-184 px
RARE_BAR_FULL = 0.47
# From its HP bar down to its body, px
RARE_BAR_BODY = 45


@dataclass
class RareSign:
    """The plate with the name of a 珍迹 kibo, or its HP bar in a fight: a sign as SpecialMarker and SpecialPlate"""
    point: tuple
    body: tuple
    name: str = ''
    side: str = ''
    distance: int = RARE_PLATE_METRES

    # Width of the name, px of a plate of normal size, and the size of this one
    width: int = 0
    scale: float = 1.

    @property
    def is_plain(self):
        """If it surely has no 异色 / 闪光 / 星彩 tag: nothing but the name was read, and it is no wider than that"""
        glyphs = len(self.name) * PLATE_GLYPH_PX
        return is_rare_plain(self.name) and glyphs * 0.6 <= self.width <= glyphs + PLATE_GLYPH_PX


def way_left(before, metres_before, here, metres, bearing):
    """
    The way on the map to a kibo, from the distance of its marker on two looks and the way walked between them. The
    marker counts the height too, which is the same on both.

    Args:
        before (tuple[float, float]): Position of the first look
        metres_before (float): Distance of the marker there
        here (tuple[float, float]): Position now
        metres (float): Distance of the marker now
        bearing (float): Of the kibo now, degrees

    Returns:
        float | None: Metres, None if she did not walk towards it far enough to tell
    """
    dx, dy = here[0] - before[0], here[1] - before[1]
    towards = dx * math.sin(math.radians(bearing)) + dy * math.cos(math.radians(bearing))
    if abs(towards) < WAY_METRES:
        return None
    left = (metres_before ** 2 - metres ** 2 - dx ** 2 - dy ** 2) / (2 * towards)
    return min(max(left, 0.), metres) if left > -WAY_METRES else None


def place_by_distances(looks):
    """
    The place of a kibo on the map, whatever its height is, from the distance of its marker at three places or more
    that are not in one line. No direction is needed.

    Args:
        looks (list[tuple[tuple[float, float], float]]): Position and metres of each look, the newest last

    Returns:
        tuple[float, float] | None: World (x, z), None if the places are too close together or in one line, or if it
            moved between the looks
    """
    if len(looks) < 3:
        return None
    (x, z), metres = looks[-1]
    ways = np.array([(px - x, pz - z) for (px, pz), _ in looks[:-1]])
    if np.linalg.svd(ways, compute_uv=False)[-1] < LOOKS_SPREAD:
        return None
    squares = [(way ** 2).sum() - far ** 2 + metres ** 2 for way, (_, far) in zip(ways, looks)]
    dx, dz = np.linalg.lstsq(2 * ways, np.array(squares), rcond=None)[0]
    return (float(x + dx), float(z + dz)) if math.hypot(dx, dz) <= metres + WAY_METRES else None


def rare_height(plane, position):
    """
    Returns:
        float | None: Height of the place of the 珍迹 kibo of a map next to a position, None if none is near
    """
    points = RARE_SPOTS[plane][3] if plane in RARE_SPOTS else ()
    near = [(math.dist((x, z), position), height) for x, height, z in points]
    return min(near)[1] if near and min(near)[0] <= RARE_SPOT_METRES else None


def is_rare_plain(name):
    """
    Returns:
        bool: If the text is the name of a 珍迹 kibo and nothing else, not 「色星云伊欧」 with a part of a tag
    """
    return bool(name) and any(name in (KiboSpecies.instances[i].cn, KiboSpecies.instances[i].jp) for i in RARE_SPECIES)


def rare_name_width(image, plate):
    """
    Returns:
        int: Width of the name under a plate, px of a plate of normal size: 29-33 for four letters. The scene left of
            it can be as bright, so it ends at the first gap wider than one between letters
    """
    x, y = plate.icon
    dx1, dy1, dx2, dy2 = (int(round(d * plate.scale)) for d in PLATE_NAME_OFFSET)
    name = image[max(y + dy1, 0):y + dy2, max(x + dx1, 0):x + dx2]
    columns = np.flatnonzero((name.min(axis=2) >= RARE_NAME_WHITE).sum(axis=0) >= 2)
    if not len(columns):
        return 0
    gaps = np.flatnonzero(np.diff(columns) > RARE_NAME_GAP * plate.scale)
    return plate_width(int(columns[-1] - columns[gaps[-1] + 1 if len(gaps) else 0] + 1), plate)


def is_rare_part(name):
    """
    Returns:
        bool: If it is the name of a 珍迹 kibo, tagged or not, or a part of it that no other species has: under a lock
            the rate covers the end of the name
    """
    if is_rare_name(name):
        return True
    return len(name) >= 3 and {i for i, species in KiboSpecies.instances.items()
                               if name in species.cn or name in species.jp} <= RARE_SPECIES and any(
        name in cn or name in jp for cn, jp in ((KiboSpecies.instances[i].cn, KiboSpecies.instances[i].jp)
                                                for i in RARE_SPECIES))


def bar_share(image, bar):
    """
    HP by the bar over an enemy. Its size changes with the distance, the level above it changes with it.

    Returns:
        float: 0 to 1, 0 if the level is not found
    """
    # Right of the element's icon
    text = image[max(bar.y - 20, 0):max(bar.y - 4, 0), bar.x + 17:bar.x + 110]
    columns = np.flatnonzero((text.min(axis=2) > 170).any(axis=0))
    if not len(columns):
        return 0.
    # Up to the first wide gap: what is bright behind it is the scene
    gaps = np.flatnonzero(np.diff(columns) > 10)
    end = 18 + columns[gaps[0] if len(gaps) else -1]
    return min(bar.w * RARE_BAR_FULL / end, 1.)


def rare_plates(image):
    """
    Returns:
        list[RareSign]: Plates with the name of a 珍迹 kibo, tagged or not
    """
    named = [(plate, plate_name(image, plate)) for plate in guard_plates(image) if has_label(image, plate)]
    return [RareSign(plate.icon, plate.body, name, width=rare_name_width(image, plate), scale=plate.scale)
            for plate, name in named if is_rare_part(name)]


class SpecialSeen(Exception):
    """Ends the walk of special_check(), with the SpecialSight"""


class SpecialKiboCatch(KiboCatch):
    # No look for the marker on its own walks
    SPECIAL_WATCH = False
    # The one walk with it, special_check()
    _special_checking = False
    kibo_on_way = ''

    special_name = ''
    special_shot = ''
    # Where it is for the player, in Chinese and English (special_where), None if unknown
    special_place = None
    # Its place by its figure on the minimap, (position, metres) of the last look at its marker, metres it is above her
    _special_icon = None
    _special_seen = ()
    _special_height = 0.
    _special_seen_saved = False
    # Where it was seen last, world (x, z); the sides it was tried from (special_around), and the first of them
    _special_at = None
    # If that is a guess: so far in the direction of its figure on the rim of the minimap
    _special_guess = False
    _special_side = 0
    _special_from = 0.
    # Star-link throws at the sign of a special kibo only (special_aim)
    _special_only = False
    # What was done since when, special_step()
    _special_steps = ()
    _special_since = 0.
    # If the view was lifted, by the aim or on the way
    _special_lifted = False
    _special_word = None
    # If only its glow was followed on the last look
    _special_tracked = False
    # If the last aim ended on a lock that could not be told to be its own
    _special_covered = False
    # On the way out of a fight; the Timer of the whole catch, None for a 珍迹 kibo
    _special_flees = False
    _special_limit = None
    # It is caught or gone, the follower kibo may come out again
    _special_over = False
    # The signs are those of a 珍迹 kibo, not of the special ones
    _rare = False
    # Its level by its plate, no (more) hits at it, the share of its HP after the last one, 0 before the first
    _rare_level = 0
    _rare_hits_over = False
    _rare_share = 0.
    _rare_hits = 0
    # The share before the last hit, and the most one hit took
    _rare_before = 1.
    _rare_strongest = 0.

    """
    Signs
    """

    def sign_markers(self):
        """
        Returns:
            list[SpecialMarker]: Markers on this screenshot of what is caught
        """
        return rare_markers(self.device.image) if self._rare else special_markers(self.device.image)

    def signs(self):
        """
        Returns:
            list[SpecialMarker | SpecialPlate | RareSign]: Its markers, else its plates
        """
        image = self.device.image
        return self.sign_markers() or (
            (rare_plates(image) or self.rare_bar_sign()) if self._rare else special_plates(image))

    """
    Record
    """

    def field_must_leave(self, groups=(), boss=None):
        # Whatever fights on its walks can be the special one: the walk goes on, nothing is hit back. The hits at a
        # 珍迹 kibo (rare_weaken) do not ask
        return True

    def handle_walk_combat(self):
        # Out of the fight at any HP: a walk that ends below FLEE_HP leaves her beside the kibo
        return True if self._special_flees else super().handle_walk_combat()

    def special_frame(self, what):
        """
        Keep a UID-masked frame, the evidence of what a special kibo looks like.

        Returns:
            str: Path, '' if not saved
        """
        from tasks.combat.boss_catch import mask_and_save_boss_screenshot
        return mask_and_save_boss_screenshot(self.device.image, prefix=f'special_{what}')

    @cached_property
    def rare_record(self):
        return RareRecord.for_config(self.config)

    @property
    def rare_species(self):
        """
        Returns:
            int: KiboSpecies id of the 珍迹 kibo of this map, 0 without one
        """
        return RARE_SPOTS[self.minimap.plane][0] if self.minimap.plane in RARE_SPOTS else 0

    def special_report(self, status, kind, action, plane=None):
        """
        Record (config/<config>.kibo_shiny.json), dashboard, push message.

        Args:
            status (str): 'seen', 'caught', 'left'
            kind (str): Kind or ''
            action (tuple[str, str]): What APC did, for the message, in Chinese and English
            plane (int | None): Map it is somewhere on, None if it is here
        """
        from module.notify import notify_lang, notify_shiny, text
        from tasks.kibo.shiny import ShinyRecord
        from tasks.map.keywords import MapPlane
        label = f'{KIND_CN[kind]}奇波'
        if self.special_name:
            label += f' {self.special_name}'
        position = self.minimap.position if plane is None else None
        plane = plane or self.minimap.plane
        record = ShinyRecord.for_config(self.config)
        species = 0
        if status == 'caught':
            species = self.caught_kibo.id if self.caught_kibo is not None else self.rare_species if self._rare else 0
        record.add(status, label, plane=plane, position=position, screenshot=self.special_shot, species=species,
                   unread=not self.special_name)
        if status == 'caught' and self.special_name:
            record.name_seen(label, since=self._special_since, species=species)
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
                     plane=plane_obj.cn if plane_obj is not None else '', position=position,
                     action=text(notify_lang(self.config), *action), screenshot=self.special_shot,
                     result='caught' if status == 'caught' else '')

    """
    Approach
    """

    def special_step(self, step):
        """
        One step of the way from the first sign to the end, special_end() writes them down in one line.
        """
        self._special_steps = (*self._special_steps, f'{step} {time.time() - self._special_since:.0f}s')

    def special_steps_clear(self, seen):
        self._special_steps, self._special_since = (), time.time()
        self._special_lifted = False
        self.special_step(seen)

    def special_marker(self, seconds=1.2):
        """
        Returns:
            SpecialMarker | None: The best marker within a moment
        """
        for _ in self.loop(timeout=seconds, skip_first=False):
            if not self.is_in_main():
                self.ui_additional()
                continue
            markers = self.sign_markers()
            if markers:
                return markers[0]
        return None

    def special_search(self, ride=False):
        """
        The marker is not in view: look around, then get on the mount, which makes the game search 100 m around.

        Args:
            ride (bool): On the mount first, its direction is known and it is too far for the marker (12-24: 16 s of
                looking around at 34 m, the marker showed 3 s after the ride began)

        Returns:
            SpecialMarker | None:
        """
        if self.is_special_hidden():
            # A fight hides it everywhere
            return None
        ridden = ride and self.special_ride_ready()
        if ridden:
            marker = self.special_ride()
            if marker is not None or self._special_icon is not None:
                return marker
        marker = self.special_marker(seconds=FIGHT_HIDES)
        if marker is not None:
            return marker
        for _ in range(3):
            self.special_look_aside(90)
            marker = self.special_sign(seconds=1.2)
            if marker is not None:
                return marker
        if not ridden and self.special_ride_ready():
            return self.special_ride()
        return None

    def special_ride_ready(self):
        return not self._rare and not self.is_field_combat() and self.mount_set(True)

    def special_ride(self):
        """
        Returns:
            SpecialMarker | None: Its marker while she rides, else _special_icon is set if its figure is on the minimap

        Pages:
            in: page_main, on the mount
            out: page_main, on foot
        """
        marker = self.special_marker(seconds=4)
        if marker is None:
            # Its figure on the minimap goes out with the ride
            self.special_here()
            self.special_on_minimap()
        self.ensure_on_foot()
        return marker

    def special_check(self, sight):
        """
        A sign seen for one look only: look from the mount here, then on the way to its place, until it shows again or
        CHECK_METRES from there nothing does.

        Args:
            sight (SpecialSight): What was seen

        Returns:
            SpecialSight | None: Seen again, None if not

        Pages:
            in: page_main
            out: page_main, on foot
        """
        logger.hr('Special kibo, seen once', level=2)
        self._special_icon = None
        place, again = sight.about, None
        # Only a message: its marker again is enough, she does not go near
        ways = CHECK_WAYS if self.special_reactions() != {'notify'} else 0
        before = far = math.inf
        for way in range(ways + 1):
            if self.is_special_hidden():
                why = 'a fight hides it'
                break
            again = self.special_check_look()
            here = self.minimap.position
            far = distance(here, place) if None not in (here, place) else math.inf
            why = f'{far:.0f} m from its place' if far < math.inf else 'its place is not known'
            if again is not None or far <= CHECK_METRES or far == math.inf or way == ways:
                break
            if before - far < CHECK_NEARER:
                why += ', no way closer'
                break
            before = far
            logger.info(f'Special kibo: not seen from here, on to ({place[0]:.0f}, {place[1]:.0f}), {far:.0f} m')
            self.SPECIAL_WATCH = self._special_checking = True
            try:
                self.kibo_goto(self.minimap.plane, place, threshold=CHECK_METRES, allow_teleport=False)
            except SpecialSeen as e:
                again = e.args[0]
                break
            finally:
                self.SPECIAL_WATCH = self._special_checking = False
            if self.special_once is not None:
                # For one look once more: nearer, or ahead now
                place, self.special_once = self.special_once.about or place, None
                before = math.inf
        self.ensure_on_foot()
        if again is not None:
            logger.warning(f'Special kibo: seen again, {again.marker or "on the minimap"}, at {again.position}')
        else:
            logger.warning(f'Special kibo: not seen again from the mount, {why}, the task goes on')
        return again

    def special_check_look(self):
        """
        Returns:
            SpecialSight | None: Its marker, turned to, or its figure on the minimap, within a moment on the mount. On
                foot, where the mount does not come, the marker reaches 35 m

        Pages:
            in: page_main
            out: page_main, on the mount
        """
        if self.is_special_hidden():
            return None
        self.special_ride_ready()
        marker = self.special_marker(seconds=FIGHT_HIDES)
        self.special_here()
        if marker is None:
            icon = minimap_special(self.device.image)
            return None if icon is None else self.special_sight_of(icon, on_minimap=True)
        for _ in range(3):
            turn = marker_turn(marker) if marker.side else 0.
            if not turn:
                break
            # At the edge it tells the side only, ahead its place
            self.special_look_aside(turn)
            marker = self.special_marker() or marker
            self.special_here()
        return self.special_sight_of(marker)

    def handle_special_marker(self):
        if self._special_checking:
            # The walk of special_check() ends as soon as the marker is confirmed
            raise SpecialSeen(self.special_sight)
        return super().handle_special_marker()

    def is_special_once(self):
        # Seen for one look on the walk of special_check(): that goes on to it, the walk does not stop
        return not self._special_checking and super().is_special_once()

    def is_rare_kibo(self):
        return not self._special_checking and super().is_rare_kibo()

    def special_look_aside(self, turn):
        """
        Turn the camera, and remember where it looks now.
        """
        self.joystick.camera_turn(turn)
        self.joystick.camera_rest()
        if self.map_camera is not None:
            self.map_camera = (self.map_camera + turn) % 360

    def special_lift_view(self):
        builder = TouchBuilder(self.device, contact=2)
        builder.down(640, 260 + LIFT_VIEW).commit().wait(30)
        for step in (1, 2, 3, 4):
            builder.move(640, 260 + LIFT_VIEW - LIFT_VIEW * step // 4).commit().wait(20)
        builder.wait(60).up().commit().send()
        # Looked at while it still turns, the marker would be above the picture once more
        for _ in self.loop(timeout=TURN_SECONDS):
            pass

    def special_camera(self, camera):
        """
        The view cone may be read the wrong way round (live 12-23: 1 where the turns had led to 167, it walked away from
        a kibo 32 m off).

        Args:
            camera (float | None): As the view cone tells it

        Returns:
            float | None: The bearing of the camera
        """
        known = self.map_camera
        if camera is None or (known is not None and abs(angle_diff(camera, known)) > 90):
            logger.info(f'Special kibo: view cone {camera}, by the turns {known}')
            return known
        self.map_camera = camera
        return camera

    def special_here(self):
        """
        Where she is. Star-link mode and the ride hide the minimap for longer than her place is kept, and a place found
        anew counts from the second look on (live JP 12-23: "no way closer" at 14 m, and left with its figure on the
        minimap).

        Returns:
            MinimapResult: Of the last look
        """
        result = self.minimap.update(self.device.image)
        if self.minimap.position is None:
            self.special_step('place looked for')
            # A new picture: the same one twice confirms nothing
            for _ in self.loop(timeout=MINIMAP_SECONDS, skip_first=False):
                result = self.minimap.update(self.device.image)
                if self.minimap.position is not None:
                    break
        return result

    def special_on_minimap(self):
        """
        Its figure on the minimap: the direction without the camera, and the place on the map, whatever its height is.

        Returns:
            MinimapSpecial | None: _special_at is set if she is on the map
        """
        icon = None if self._rare else minimap_special(self.device.image)
        if icon is None:
            return None
        here = self.minimap.position
        place = star_world(self.minimap, icon)
        if here is not None and place is not None:
            if icon.on_rim:
                angle = math.radians(icon.bearing)
                place = here[0] + RIM_METRES * math.sin(angle), here[1] + RIM_METRES * math.cos(angle)
            # On the rim it may be farther: a direction, no place
            self._special_at = None if icon.on_rim else place
            self._special_guess = False
            self._special_icon = place
        return icon

    def special_escape(self):
        """
        Low HP, or knocked out again and again: run back, nothing is hit
        """
        logger.warning(f'Special kibo: run away from it, HP {self.hp_ratio():.0%}')
        self.field_kibo_away()
        self.field_retreat()

    def special_hands_on(self):
        """
        A touch of the stick keeps native auto battle off: it takes over ~30 s after the last input, and would hit it.
        """
        if self.is_auto_fighting():
            self.joystick_hold(dx=0, dy=40, duration=0.1)

    def special_calm(self, limit=CALM_LIMIT):
        """
        Out of its reach, nothing pressed but the stick to end native auto battle.

        Args:
            limit (float): Seconds

        Returns:
            bool: If the fight ended
        """
        quiet = Timer(CALM_SECONDS, count=3).start()
        for _ in self.loop(timeout=limit, skip_first=False):
            if not self.is_in_main():
                self.ui_additional()
                continue
            if self.is_special_hidden():
                quiet.reset()
                self.special_hands_on()
            elif quiet.reached():
                return True
        logger.warning('Special kibo: the fight does not end')
        return False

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
                camera = self.special_camera(self.minimap.update(self.device.image).camera)
                if camera is not None:
                    self.special_place = special_where(marker.distance, marker_bearing(marker, camera),
                                                       high=marker.side == 'up')
                return
            self.special_look_aside(turn)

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
            signs = self.signs()
            if signs:
                return min(signs, key=lambda sign: bool(sign.side))
        return None

    def special_there(self, metres, bearing, high):
        """
        Where it is, for the player.
        """
        self.special_place = special_where(metres, bearing, high=high, height=self._special_height)

    def special_locate(self, sign, steep=''):
        """
        Remember where it stands (_special_at), from a sign on screen.

        Args:
            sign (SpecialMarker | SpecialPlate):
            steep (str): 'up' or 'down' if it is above or below the picture: its distance is mostly height

        Returns:
            tuple[float, float, float | None]: Its bearing, metres, and the camera's, None if the camera is unreadable
        """
        result = self.special_here()
        here, camera = result.position or self.minimap.position, self.special_camera(result.camera)
        if camera is None:
            return 0., 0., None
        bearing, metres = marker_bearing(sign, camera), sign.distance or CATCH_METRES * 2
        self._special_height = 0.
        icon = self.special_on_minimap()
        if icon is not None:
            if abs(angle_diff(icon.bearing, bearing)) > 45:
                logger.info(f'Special kibo: {bearing:.0f} by its marker, {icon.bearing:.0f} on the minimap')
            bearing = icon.bearing
        if here is None or (icon is None and not steep and sign.side and marker_turn(sign)):
            return bearing, metres, camera
        place = self._special_at if icon is not None and not icon.on_rim else None
        if icon is None and sign.distance:
            self._special_seen = [*self._special_seen[-LOOKS_KEPT:], (here, metres)]
            place = place_by_distances(self._special_seen)
            if place is not None and distance(here, place) > 1:
                bearing = math.degrees(math.atan2(place[0] - here[0], place[1] - here[1])) % 360
            way = way_left(*self._special_seen[-2], here, metres, bearing) \
                if place is None and not steep and len(self._special_seen) > 1 else None
            if way is not None:
                place = (here[0] + way * math.sin(math.radians(bearing)),
                         here[1] + way * math.cos(math.radians(bearing)))
        if place is not None and sign.distance and distance(here, place) <= sign.distance:
            # The marker counts the height, the map does not
            height = math.sqrt(sign.distance ** 2 - distance(here, place) ** 2)
            # Below the crosshair of a lifted view it may be above her too
            sure = steep or sign.side or not self._special_lifted or sign.point[1] < CROSSHAIR[1]
            if height >= HEIGHT_METRES and sure:
                above = (steep or sign.side) == 'up' or (not steep and sign.point[1] < CROSSHAIR[1])
                self._special_height = height if above else -height
        if steep and place is None:
            self._special_at = None
        elif place is None and icon is None and sign.distance:
            place = (here[0] + sign.distance * math.sin(math.radians(bearing)),
                     here[1] + sign.distance * math.cos(math.radians(bearing)))
        if place is not None:
            self._special_at, self._special_guess = place, False
        return bearing, metres, camera

    def special_front(self):
        """
        Turn until its sign is in the picture: in star-link mode a look takes 3 s and more, and shows less (12-24: twice
        started with the kibo beside the picture, 26 and 42 s without a throw).

        Returns:
            SpecialMarker | SpecialPlate | None: Its sign, None if there is none in front and to both sides
        """
        sign = self.special_sign()
        last = 0.
        for _ in range(FRONT_TURNS):
            turn = marker_turn(sign) if sign is not None and sign.side else 0.
            if not turn:
                break
            if turn * last < 0:
                # Turned past it: a marker at the edge tells the side only
                turn = math.copysign(min(abs(turn), abs(last) / 2), turn)
            last = turn
            self.special_look_aside(turn)
            sign = self.special_sign()
        if sign is not None:
            return sign
        # The marker goes out close by: it is beside her, or hidden
        for turn in FRONT_LOOKS:
            self.special_look_aside(turn)
            sign = self.special_sign()
            if sign is not None:
                return sign
        self.special_look_aside(-sum(FRONT_LOOKS))
        return None

    def special_turn(self):
        """
        Turn to where it was seen last.
        """
        here = self.minimap.position
        if self._special_at is not None and here is not None and distance(here, self._special_at) > 1:
            self.camera_set(math.degrees(math.atan2(self._special_at[0] - here[0], self._special_at[1] - here[1])),
                            threshold=10)

    def special_far(self, sign):
        """
        Args:
            sign (SpecialMarker | SpecialPlate):

        Returns:
            bool: If no star-link is tried at this distance. A 珍迹 kibo is walked to by its place on the map
        """
        return not self._rare and sign.distance > CATCH_REACH

    def special_too_far(self):
        """
        Returns:
            bool: If its marker on this screenshot tells it is out of reach. Close by the marker goes out and the plate
                shows, a marker far off is another one's then
        """
        markers = self.sign_markers()
        if not markers or not all(self.special_far(marker) for marker in markers) \
                or special_plates(self.device.image):
            return False
        logger.info(f'Special kibo: {markers[0].distance} m off, too far for star-link')
        return True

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
        # A revive or a teleport brings it out, and it would hit the kibo
        self.special_follower_away()
        if position is not None:
            self._special_at = position
        if around:
            sign = self.special_around()
            if sign is not None and not self.special_far(sign):
                return sign
        nearest = math.inf
        blocked = turns = lifts = 0
        last = 0.
        behind = False
        sides = set()
        ride = False
        gone_to = self._special_at is None
        travelled = False
        steep = ''
        cross = 0
        self._special_seen = []
        for _ in range(APPROACH_STEPS + APPROACH_TURNS + LIFTS + 2 + len(CROSS_TURNS) * (STEEP_TURNS + 1)):
            if self._special_limit is not None and self._special_limit.reached():
                return None
            marker = self.special_sign()
            if marker is None and self.special_metres() <= CLOSE_METRES:
                # So close the marker is gone, its plate is off screen or behind something
                self.special_turn()
                marker = self.special_sign()
                if marker is None and self._special_guess:
                    # It is farther on in that direction, not behind a rock here (12-24: five sides of an empty place,
                    # 130 s, the kibo 40 m on). The search below finds its marker or its figure on the minimap
                    logger.info('Special kibo: only its direction was known, not here')
                    self._special_at, self._special_guess = None, False
                    gone_to = ride = True
                    continue
                marker = marker or self.special_around()
                if marker is None or not self.special_far(marker):
                    return marker
                # It was thought to be here, its marker tells it is not: on to it
                logger.info(f'Special kibo: not here, {marker.distance} m off')
            if marker is None:
                if not gone_to and (position is not None or self.special_metres() > CATCH_REACH):
                    # Back to where it stood, after a fight 40 m away or from a node
                    if self.special_metres() > WITHDRAW_METRES * 2 and not travelled:
                        # The way may teleport or end in a revive: the own kibo is put away before the last metres
                        travelled = True
                        self.world_goto(self.minimap.plane, self._special_at, threshold=TRAVEL_METRES,
                                        allow_teleport=not self._rare)
                        self.ensure_on_foot()
                        self.special_follower_away()
                    else:
                        gone_to = True
                        self.goto(Waypoint(self._special_at, threshold=CATCH_METRES, timeout=40))
                    continue
                self._special_icon = None
                marker, ride = self.special_search(ride=ride), False
                if marker is None and self._special_icon is not None:
                    here = self.minimap.position
                    if blocked >= 2:
                        return None
                    self.goto(Waypoint(self._special_icon, threshold=CATCH_METRES, timeout=40))
                    if None in (here, self.minimap.position) or distance(here, self.minimap.position) < WAY_METRES:
                        blocked += 1
                    continue
                if marker is None:
                    return None
            if marker.side not in sides:
                # A frame of the marker at each edge and on screen, for the detector's tests
                sides.add(marker.side)
                self.special_frame(f'marker_{marker.side or "inside"}_{marker.distance}m')
            if marker.side == 'up' and lifts < LIFTS:
                # An aim before may have left the view low: it is above the picture, not above her
                lifts += 1
                self._special_lifted = True
                self.special_step('view lifted')
                self.special_lift_view()
                continue
            turn = marker_turn(marker) if marker.side else 0.
            steep = marker.side if marker.side in ('up', 'down') else ''
            if abs(turn) > 90:
                if behind:
                    # Down there again after the turn round: it is not behind her but far below
                    marker, turn = replace(marker, side=''), 0.
                behind = True
            if turn and turns < (STEEP_TURNS if steep else APPROACH_TURNS):
                turns += 1
                if turn * last < 0:
                    # Turned past it: a marker at the edge tells the side only
                    turn = math.copysign(min(abs(turn), abs(last) / 2), turn)
                last = turn
                self.special_look_aside(turn)
                continue
            turns, last, behind = 0, 0., False
            bearing, metres, camera = self.special_locate(marker, steep=steep)
            here = self.minimap.position
            if camera is None:
                self.special_look_aside(30)
                continue
            self.special_there(marker.distance, bearing, marker.side == 'up')
            if metres <= CATCH_METRES or (blocked and metres <= CATCH_REACH):
                self.special_step(f'there, {metres:.0f} m')
                self.camera_set(bearing, threshold=8)
                return self.special_front() or marker
            if blocked >= 2 or here is None:
                logger.warning(f'No way closer to the special kibo than {metres:.0f} m')
                sign = self.special_around()
                return None if sign is not None and self.special_far(sign) else sign
            if steep and self._special_at is None and cross < len(CROSS_TURNS):
                # High above or far below, where on the map is not known: looks from places not in one line tell it
                angle = math.radians(bearing + CROSS_TURNS[cross])
                cross += 1
                self.goto(Waypoint((here[0] + CROSS_METRES * math.sin(angle), here[1] + CROSS_METRES * math.cos(angle)),
                                   threshold=2., blocked_threshold=4., timeout=15))
                continue
            if self._special_height and self._special_at is not None:
                # On another level: the way there may lead around
                height = self.nav_height_here(here)
                logger.info(f'Special kibo at ({self._special_at[0]:.0f}, {self._special_at[1]:.0f}), '
                            f'{self._special_height:+.0f} m')
                if not self.world_goto(self.minimap.plane, self._special_at, threshold=CATCH_METRES / 2,
                                       height=None if height is None else height + self._special_height,
                                       allow_teleport=False):
                    # Straight up the slope (live 12-23: 12 m were left)
                    self.goto(Waypoint(self._special_at, threshold=3., blocked_threshold=6., timeout=30))
                # Its height above her is another one now
                self._special_seen = []
                self.ensure_on_foot()
            else:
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
        if marker is not None and marker.side:
            # Not in the picture, every plate there is that of another kibo (12-24: an ordinary 冰灵偶, taken for 闪光)
            return ''
        point = marker.point if marker is not None else (640, 300)
        for _ in self.loop(timeout=1.5, skip_first=False):
            plates = [p for p in guard_plates(self.device.image) if has_label(self.device.image, p)]
            if not plates:
                continue
            plate = min(plates, key=lambda p: math.dist(p.icon, point))
            name = species_cut(plate_name(self.device.image, plate))
            if name:
                self._special_plate = plate
                return name
        return ''

    def special_name_here(self, sign=None):
        """
        Args:
            sign (SpecialMarker | SpecialPlate): Of the approach a moment ago

        Returns:
            str: Its name, below the word SPECIAL where that shows: the plate of another kibo may be nearer or in front
                of it (12-24: 摩空球 told, a 辣鸡 caught). Beside a marker only if that is in the picture now and close:
                else the plate nearest to where it was is that of an ordinary kibo, and a plain name reads as 闪光.
                '' if not
        """
        name = species_cut(getattr(sign, 'name', ''))
        if special_kind(name):
            return name
        self.special_sign()
        word = False
        for _ in self.loop(timeout=1.5, skip_first=False):
            plates = special_plates(self.device.image)
            if not plates and not word:
                break
            word = True
            name = next((read for plate in plates if special_kind(read := species_cut(
                special_plate_name(self.device.image, plate)))), '')
            if name:
                return name
        if word:
            return ''
        sign = next((s for s in self.signs() if not s.side and not self.special_far(s)), None)
        return self.special_read_name(sign) if sign is not None else ''

    _special_plate = None

    """
    Catch
    """

    def special_target(self, near=None):
        """
        Where the kibo is on this screenshot, by its own sign only.

        Args:
            near (SpecialPlate | None): The word as it was read last, where it is expected now

        Returns:
            tuple[tuple[int, int], str] | None: Screen point of its body and what tells it, None without a sign
        """
        image = self.device.image
        plate = track_special(image, near) if near is not None else None
        self._special_tracked = plate is not None
        if plate is not None:
            self._special_word = plate
            return plate.body, 'plate'
        marker = marker_over_crosshair(image, rare=self._rare)
        if marker is None:
            markers = [marker for marker in self.sign_markers() if not marker.side]
            marker = min(markers, key=lambda m: math.dist(m.point, CROSSHAIR)) if markers else None
        if marker is not None:
            # The rate covers the metres below the marker once it is locked
            metres = marker.distance or min(self.special_metres(), CATCH_METRES)
            below = min(max(MARKER_BODY / max(metres, 1), 30), 130)
            return (int(marker.point[0]), int(marker.point[1] + below)), 'marker'
        if self._rare:
            return self.rare_target()
        plate = read_special(image, AIM_WORD, reach=AIM_WORD_REACH)
        if plate is None:
            plates = special_plates(image)
            plate = min(plates, key=lambda p: math.dist(p.body, CROSSHAIR)) if plates else None
        if plate is None:
            return None
        self._special_word = plate
        return plate.body, 'plate'

    def special_word_ahead(self):
        """
        The last look before a card flies, on the screenshot that shows the lock: the word itself, above the crosshair.
        The glow it was followed by may be that of something else, and the kibo walks on.

        Returns:
            bool:
        """
        followed, image = self._special_word, self.device.image
        near = track_special(image, followed) or followed
        plate = read_special(image, near.point, reach=WORD_REACH)
        self._special_word = plate
        if plate is None:
            return False
        # Something beside the word may be read as a part of it
        self._special_word = plate = replace(plate, width=min(plate.width, followed.width))
        x, y = plate.body
        return abs(x - CROSSHAIR[0]) <= AIM_NEAR[0] and abs(y - CROSSHAIR[1]) <= AIM_NEAR[1]

    def special_other_ahead(self):
        """
        Returns:
            bool: If the plate of another kibo tells that this one stands at the crosshair, before it or behind it: the
                lock may be on that one
        """
        image, word = self.device.image, self._special_word
        for plate in guard_plates(image, area=FRONT_AREA):
            if not has_label(image, plate):
                continue
            right, down = ((plate.icon[i] - word.point[i]) / word.width for i in (0, 1))
            if OWN_LEVEL[0][0] <= right <= OWN_LEVEL[0][1] and OWN_LEVEL[1][0] <= down <= OWN_LEVEL[1][1]:
                continue
            scale = plate_scale(image, plate) or plate.scale
            aside = abs((CROSSHAIR[0] - plate.icon[0]) / scale - PLATE_BODY[0])
            if aside <= FRONT_BODY[0] and FRONT_BODY[1] <= (CROSSHAIR[1] - plate.icon[1]) / scale <= FRONT_BODY[2]:
                logger.info(f'Special kibo: {plate} is at the crosshair too, no throw')
                return True
        return False

    def special_aim_covered(self, timer):
        """
        Args:
            timer (Timer): Of this aim, runs from the first lock that could not be told to be its own

        Returns:
            bool: If it was waited for long enough
        """
        if not timer.started():
            timer.start()
        self._special_covered = timer.reached()
        if self._special_covered:
            logger.info('Special kibo: hidden on the lock, no throw, from another side')
        return self._special_covered

    def special_aim(self, min_rate=0.):
        """
        starlink_aim() for a special kibo: the crosshair goes to its marker or the word SPECIAL on its plate, and the
        card flies only while one of them stands above the crosshair and the game shows a lock. Without a sign nothing
        is thrown: the lock can be on any kibo nearby (12-22: two 闪耀 cards went to others), and the rate tells
        nothing, a 闪耀 card has 100 % at a special one too.

        Args:
            min_rate (float): Cancelled with aim_low_rate below this rate, percent

        Returns:
            bool: If thrown

        Pages:
            in: star-link mode, the throw button not held
            out: star-link mode, the card thrown or the aim cancelled
        """
        self.aim_last = self.aim_error = None
        self.aim_rate = 0.
        self.aim_how = ''
        self.aim_low_rate = self.aim_full = False
        self.aim_progress = None
        self.aim_offset = (0, 0)
        self._special_word = None
        self._special_covered = False
        thrown = False
        stopped = None
        blind = turns = rises = looks = 0
        since, unlocked = time.time(), Timer(AIM_UNLOCKED_SECONDS, count=AIM_UNLOCKED)
        covered = Timer(AIM_HIDDEN_SECONDS, count=3)
        # Seconds and px off the crosshair of each look, for the log
        way = []
        # Where the finger looks around from, the way it went when the sign was lost, and if the lock is its own
        base, lost, own = (0, 0), None, False
        hold = self.aim_hold()
        if hold is None:
            return False
        try:
            for _ in self.loop(timeout=AIM_SECONDS):
                self.aim_check()
                looks += 1
                target = self.special_target(self._special_word)
                if target is None:
                    self._special_word = None
                    if own and self.is_target_locked():
                        # Leaves hide the plate and the marker in turns (12-22): held on the lock until one shows
                        if self.special_aim_covered(covered):
                            break
                        continue
                    own = False
                    # Its marker at the edge tells the side, else on the way it was seen last. Nothing is thrown there
                    # The nearest of several, one with an unread distance may be near
                    aside = min((marker for marker in self.sign_markers() if marker.side),
                                key=lambda marker: marker.distance or CATCH_REACH, default=None)
                    if aside is not None and self.special_far(aside):
                        logger.info(f'The special kibo is {aside.distance} m off, no throw')
                        break
                    turn = marker_turn(aside) if aside is not None else 0.
                    rise = 0
                    if aside is not None and aside.side == 'up' and rises < AIM_RISES:
                        # The view is too low for it, and a way up looks like one to the side in part
                        rises += 1
                        self._special_lifted = True
                        self.special_step('aim lifted')
                        rise, turn = AIM_RISE, turn / 2
                    if rise or turn and turns < APPROACH_TURNS:
                        turns += not rise
                        base, lost = (hold.offset[0] + round(turn * AIM_DEGREE), hold.offset[1] + rise), None
                        hold.move(base, wait=300)
                        continue
                    if lost is not None:
                        base, lost = (hold.offset[0] + lost[0], hold.offset[1] + lost[1]), None
                        hold.move(base, wait=300)
                        continue
                    if blind >= len(AIM_LOOK):
                        logger.info('No sign of the special kibo in star-link mode, no throw')
                        break
                    hold.move((base[0] + AIM_LOOK[blind][0], base[1] + AIM_LOOK[blind][1]), wait=300)
                    blind += 1
                    continue
                body, sign = target
                ex, ey = body[0] - CROSSHAIR[0], body[1] - CROSSHAIR[1]
                way.append(f'{time.time() - since:.1f}s {ex:+d},{ey:+d}')
                ahead = abs(ex) <= AIM_NEAR[0] and abs(ey) <= AIM_NEAR[1]
                own = ahead and (own or not self._special_tracked)
                if ahead:
                    # The word took up to a second to read
                    self.aim_screenshot()
                    if self.is_target_locked():
                        word = True
                        if sign == 'plate' and self._special_word is not None:
                            word = self.special_word_ahead()
                            if self._special_word is None:
                                # Looked for from here, not from where the finger went down
                                base, lost = hold.offset, None
                            if self._special_word is None or word and self.special_other_ahead():
                                if self.special_aim_covered(covered):
                                    break
                                continue
                        if word:
                            self.aim_how = f'special {sign}'
                            self.aim_rate = self.starlink_rate()
                            self.aim_progress = self.starlink_progress()
                            self.aim_error = (ex, ey) if (ex, ey) != (0, 0) else (1, 0)
                            self.aim_offset = hold.offset
                            self.aim_low_rate = 0 < self.aim_rate < min_rate
                            thrown = not self.aim_low_rate
                            break
                        # It walked on, or the middle of its glow is ahead and that of the word is not: after the word
                        body = self._special_word.body
                        ex, ey, own = body[0] - CROSSHAIR[0], body[1] - CROSSHAIR[1], False
                    else:
                        if not unlocked.started():
                            unlocked.start()
                        if unlocked.reached():
                            if self._special_tracked and not self.special_word_ahead() and self._special_word is None:
                                # It was the glow of something else
                                unlocked.clear()
                                base, lost = hold.offset, None
                                continue
                            logger.info('The special kibo is ahead, but the game does not lock it from here')
                            break
                    if max(abs(ex), abs(ey)) <= AIM_ON:
                        self.aim_nudge(hold)
                        continue
                x, y = hold.offset
                step = round(ex / AIM_GAIN * 0.8), round(ey / AIM_GAIN_Y * 0.8)
                lost = None if own else step
                hold.move((x + step[0], y + step[1]), wait=180)
                if self._special_word is not None:
                    px, py = self._special_word.point
                    self._special_word = replace(self._special_word, point=(
                        px - round(step[0] * AIM_GAIN), py - round(step[1] * AIM_GAIN_Y)))
        except AimStopped as e:
            stopped = e
        finally:
            if thrown:
                hold.release_moving(steps=SPECIAL_RELEASE_STEPS)
                self.special_frame('throw')
            elif stopped is not None:
                self.aim_stop(hold, stopped)
            else:
                self.aim_cancel(hold)
            if self.map_camera is not None:
                # The view stays where the finger turned it, thrown or not
                self.map_camera = (self.map_camera + hold.offset[0] / AIM_DEGREE) % 360
        if thrown:
            logger.info(f'Star-link throw ({self.aim_how}) at {hold.offset[0]:+d},{hold.offset[1]:+d}, '
                        f'rate {self.aim_rate}%')
        logger.attr('SpecialAim', f'{looks} looks, {time.time() - since:.1f}s, thrown: {thrown}, '
                                  f'way {" ".join(way[:30])}')
        return thrown

    def _level_camera_pitch(self):
        # A fixed drag down: after an aim that went up a little, she looked at the ground and the kibo was out of the
        # picture (live JP 12-23). Only if a bright sky hides the HUD
        if self._special_only:
            for _ in self.loop(timeout=HUD_SECONDS, skip_first=False):
                if self.is_in_main() or self.is_in_starlink():
                    return
        super()._level_camera_pitch()

    def starlink_aim(self, *args, **kwargs):
        if self._special_only:
            return self.special_aim(min_rate=kwargs.get('min_rate', 0.))
        return super().starlink_aim(*args, **kwargs)

    def special_follower_away(self):
        """
        The own kibo is put away. Its button is unread for a moment while it comes out, or over a bright scene: that is
        no proof that it is away.
        """
        for _ in self.loop(timeout=FOLLOWER_SECONDS, skip_first=False):
            if self.follower_state():
                break
        else:
            logger.warning('Special kibo: the button of the own kibo is not readable')
        self.kibo_follower_away()

    def special_throw_log(self):
        """
        What the way it is caught is judged by, before every star-link: a line and a frame. The rate and what became of
        the card are in KiboThrows.
        """
        here, limit = self.minimap.position, self._special_limit
        logger.attr('SpecialThrow', ', '.join([
            'fight' if self.is_special_hidden() else 'calm',
            f'HP {self.hp_ratio():.0%}' if self.is_hp_bar() else 'HP unread',
            f'own kibo {self.follower_state() or "unread"}',
            f'{self.special_metres():.0f} m, height {self._special_height:+.0f}',
            f'she {"unknown" if here is None else f"({here[0]:.0f}, {here[1]:.0f})"}',
            '' if limit is None else f'{limit.current_time():.0f} s of {limit.limit:.0f}']))
        self.special_frame('star')

    def special_throw(self, throws=SHINY_THROWS, min_rate=0.):
        """
        Star-link at what is in the middle of the screen. Its own auto battle and kibo do not hit it.

        Returns:
            str: catch()
        """
        self.special_follower_away()
        self.special_throw_log()
        self._special_covered = False
        extra = {}
        if self._special_only:
            # Its own aim. Not locked on to: that would take whatever stands nearest
            extra = {'use_plates': False}
        elif self._kibo_spot_has_aggro_bar():
            # Its plate gave way to an HP bar: it fights. Locking on is no attack
            self.field_tap(FIGHT_LOCKON)
            extra = {'sweep': wild_fly_sweep, 'use_plates': False}
        self.special_hands_on()
        group = self.config.SpecialKibo
        return self.catch(card=CARD_ORDER[group.Card], reserve=group.CardReserve, throws=throws, min_rate=min_rate,
                          **extra)

    def special_gone(self):
        """
        Returns:
            bool: If neither its marker, its plate nor its figure on the minimap shows, as long as no fight may hide it.
                All around: within about 10 m the marker is gone and its plate is only seen by who looks at it. One
                that stood behind her was reported gone and followed her (live 12-23)
        """
        if self._special_at is not None and self.special_metres() > MARKER_RANGE - CATCH_METRES:
            # Too far from where it stood to tell
            return False
        if not self.special_quiet(FIGHT_HIDES + GONE_SECONDS):
            return False
        for _ in range(3):
            self.special_look_aside(90)
            if not self.special_quiet(GONE_SECONDS):
                return False
        return True

    def special_quiet(self, seconds):
        """
        Returns:
            bool: If nothing shows of it, nor of a fight, for so many seconds
        """
        quiet = Timer(seconds, count=2).start()
        for _ in self.loop(timeout=30, skip_first=False):
            if not self.is_in_main():
                self.ui_additional()
                continue
            if self.signs() or self.special_on_minimap() is not None:
                return False
            if self.is_special_hidden():
                if not self._rare:
                    # Out of the fight first
                    return False
                quiet.reset()
            if quiet.reached():
                return True
        return False

    def special_tired(self):
        """
        Returns:
            bool: If the member on the field has less than REST_HP
        """
        return self.is_hp_bar() and self.hp_ratio() < REST_HP

    def special_withdraw(self):
        """
        Away from the kibo until the fight is over, and healthy again. The rate its cards gained stays.

        Returns:
            bool: If it is calm

        Pages:
            in: page_main
            out: page_main, on foot
        """
        logger.info('Special kibo: away from the fight, back once it is calm')
        self.special_step('withdraw')
        self._special_flees = True
        try:
            return self._special_withdraw()
        finally:
            self._special_flees = False

    def _special_withdraw(self):
        for turn in WITHDRAW_TURNS:
            here, kibo = self.minimap.position, self._special_at
            if here is None or kibo is None:
                self.field_kibo_away()
                self.field_retreat()
            else:
                angle = math.atan2(here[0] - kibo[0], here[1] - kibo[1]) + math.radians(turn)
                self.goto(Waypoint((here[0] + WITHDRAW_METRES * math.sin(angle),
                                    here[1] + WITHDRAW_METRES * math.cos(angle)),
                                   threshold=8., blocked_threshold=15., timeout=25))
                self.ensure_on_foot()
            if self.special_calm(limit=CALM_SECONDS * 3):
                self.special_rest()
                return True
        return False

    def special_rest(self):
        """
        The healthiest member comes in; if none has REST_HP, the star node of the map heals the team. special_approach()
        walks back from there.

        Pages:
            in: page_main, no fight
            out: page_main
        """
        if not self.special_tired():
            return
        sides, slots = self.team_side_hp(), self.team_side_slots()
        best = max(((hp or 0., slot) for hp, slot in zip(sides, slots) if slot is not None), default=(0., None))
        if best[0] >= REST_HP and self.team_active_set(best[1]):
            return
        nodes = [node for node in self.world_teleports(self.minimap.plane)
                 if node.kind == 'star_node' and node.position and node.landing]
        here = self._special_at or self.minimap.position
        if not nodes or here is None:
            return
        node = min(nodes, key=lambda node: distance(node.landing, here))
        logger.info(f'Special kibo: the team is healed at {node.cn}')
        if not self.teleport(node):
            self.ui_goto_main()
            return
        self.map_init(node.arrival_plane, node.landing)
        # The game brings it out after a teleport
        self.special_follower_away()
        self.goto(Waypoint(tuple(node.position), threshold=3.2, timeout=15))
        self.ensure_on_foot()
        for _ in self.loop(timeout=8):
            if not self.is_hp_bar() or self.hp_ratio() >= HEALED_HP:
                break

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
        Throw at it as long as its marker or its plate is here, for CatchMinutes, with CatchCards cards and down to the
        cards kept back. One card a time: a kibo that fights is thrown at in calm only, she flies out of the fight
        first and comes back. A 珍迹 one is weakened, so its fight goes on.
        It is left when it knocks her out of star-link mode KNOCK_OUTS times in a row, a 珍迹 one after RARE_ROUNDS of
        that.

        Returns:
            str: 'caught', 'gone', 'no_card', 'box_full', 'knocked', 'limit', 'weak', 'left'; 'special' if another
                special kibo is next to a 珍迹
        """
        self._special_only = True
        try:
            return self._special_catch()
        finally:
            self._special_only = False

    def _special_catch(self):
        limit = self._special_limit or Timer(RARE_SECONDS).start()
        cards = 0
        escapes = lost = unlocked = unreadable = 0
        rested = False
        rounds = RARE_ROUNDS if self._rare else 1
        self.knocked_out = 0
        while not limit.reached():
            if self._rare and self.special_near():
                logger.warning('A special kibo is here: cards only')
                return 'special'
            calmed = False
            if not self._rare and self.special_too_far():
                # No card reaches it, and the lock is on another kibo there
                lost += 1
                if self.special_approach() is None and self.special_gone():
                    return 'gone'
                if lost >= LOST_LOOKS:
                    break
                continue
            if not self._rare and (self.is_special_hidden() or not rested and self.special_tired()):
                calm = self.special_withdraw()
                # Nothing heals the team: not tried again before every throw
                rested = calm and self.special_tired()
                if calm and self.is_hp_bar() and self.hp_ratio() < ESCAPE_HP:
                    return 'weak'
                if not calm or self.special_approach() is None:
                    if self.special_gone():
                        return 'gone'
                    lost += 1
                    if lost >= LOST_LOOKS:
                        break
                    continue
            if self._rare and self.hp_ratio() < ESCAPE_HP and self.is_hp_bar() and escapes < ESCAPES:
                escapes += 1
                self.special_escape()
                around, result = False, 'escape'
            else:
                result = self.special_throw(throws=SPECIAL_THROWS if self._rare else 1, min_rate=self.rare_min_rate())
                logger.attr('SpecialCatch', f'{result}, {self.throws_log}')
                self.special_step(f'star-link {result}')
                # One that missed comes back
                cards += sum(row.get('result') != 'miss_refunded' for row in self.throws_log)
                if not self._rare and self.throws_log:
                    # A card flew: knocked out after it is no way that is closed
                    self.knocked_out = 0
                if self.knocked_out >= KNOCK_OUTS:
                    rounds -= 1
                    logger.warning(f'Special kibo: knocked out {self.knocked_out} times in a row, '
                                   + ('one more round once it is calm' if rounds else 'leave it'))
                    self.special_escape()
                    if not rounds or not self.special_calm():
                        return 'knocked'
                    self.knocked_out = 0
                    calmed = True
                elif result == 'caught':
                    # Only what stood under its sign was thrown at. Another species, or an unread one: the marker is
                    # looked for as long as a fight may hide it
                    self.special_frame('caught')
                    species = self.caught_kibo
                    names = (species.cn, species.jp) if species is not None else ()
                    same = any(name and name in self.special_name for name in names)
                    if self.special_sign(seconds=2. if same else FIGHT_HIDES + GONE_SECONDS) is None:
                        return 'caught'
                    logger.warning('A special kibo is still here: another one, or another kibo was caught')
                elif result == 'no_card':
                    return 'no_card'
                elif result == 'card_unreadable':
                    unreadable += 1
                    if unreadable >= 3:
                        return 'no_card'
                    logger.warning(f'Special kibo: card_unreadable ({unreadable}/3), retrying')
                elif not self._rare and cards >= self.config.SpecialKibo.CatchCards:
                    logger.warning(f'Special kibo: {cards} cards thrown, the most the player set')
                    return 'limit'
                elif result == 'box_full':
                    return 'box_full'
                elif result == 'low_rate':
                    self.rare_weaken()
                elif result == 'refused' or self._rare and self.is_special_hidden():
                    self.special_step_back()
                # Nothing locked twice in a row: something is between. Knocked out says nothing about that
                unlocked = unlocked + 1 if result == 'none' and not self.knocked_out else 0
                around = unlocked >= 2 or result == 'none' and self._special_covered
                if around:
                    unlocked = 0
            if result != 'card_unreadable':
                unreadable = 0
            if self.special_approach(around=around) is not None:
                lost = 0
                if calmed:
                    self.rare_calmed()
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

    def special_near(self):
        """
        Returns:
            bool: If a 异色 / 闪光 / 星彩 kibo shows, next to the 珍迹 one or this one itself: nothing is hit then
        """
        image = self.device.image
        return bool(special_markers(image) or special_plates(image) or special_fight_plates(image))

    def rare_target(self):
        """
        special_target() without its marker in sight

        Returns:
            tuple[tuple[int, int], str] | None:
        """
        signs = rare_plates(self.device.image)
        if signs:
            return min(signs, key=lambda sign: math.dist(sign.body, CROSSHAIR)).body, 'plate'
        bar = self.rare_bar_sign()
        return (bar[0].body, 'bar') if bar else None

    def rare_bar(self):
        """
        Returns:
            EnemyBar | None: Its HP bar: the only one on screen, with the level of its plate above it
        """
        image = self.device.image
        bars = enemy_bars(image)
        if len(bars) != 1:
            return None
        x1, y1, x2, y2 = RARE_BAR_LEVEL
        x, y = bars[0].x, bars[0].y
        text = Ocr((max(x + x1, 0), max(y + y1, 0), x + x2, max(y + y2, 1)),
                   name='OCR_BAR_LEVEL').ocr_single_line(image)
        found = re.search(r'(\d{1,3})$', text.strip())
        return bars[0] if found and int(found.group(1)) == self._rare_level else None

    def rare_bar_sign(self):
        """
        Returns:
            list[RareSign]: Its HP bar, which its name gave way to when it was hit
        """
        bar = self.rare_bar() if self._rare_share else None
        if bar is None:
            return []
        x, y = bar.center
        return [RareSign((x, y), (x, y + RARE_BAR_BODY))]

    def rare_level(self):
        """
        Returns:
            int: Level on its plate, 0 if unreadable or the plate is not that of a plain one
        """
        for _ in self.loop(timeout=RARE_PLATE_SECONDS, skip_first=False):
            signs = rare_plates(self.device.image)
            if not all(sign.is_plain for sign in signs):
                return 0
            for sign in signs:
                x, y = sign.point
                left, near, half = (int(round(d * sign.scale)) for d in (50, 9, 9))
                text = Ocr((max(x - left, 0), max(y - half, 0), x - near, y + half),
                           name='OCR_PLATE_LEVEL').ocr_single_line(self.device.image)
                found = re.search(r'(\d{1,3})', text)
                if found:
                    return int(found.group(1))
        return 0

    def rare_beatable(self):
        """
        Returns:
            bool | None: If the team is strong enough for it. None for cards only: a level is not known, or the team
                is so far above it that the first hit could be too much
        """
        level = self._rare_level = self.rare_level()
        self.config.GrowTeamLevel.update()
        team = int(self.config.GrowTeamLevel.Value or 0)
        logger.attr('RareLevel', f'kibo {level}, team {team}')
        if not level or not team or team - level > RARE_LEVEL_BELOW:
            return None
        return level <= team + RARE_LEVEL_MARGIN

    def rare_count(self, plane):
        """
        One more try at the kibo of a map, kept before it starts: it may end in an error, 「wait」 always does.
        """
        if plane in RARE_SPOTS:
            row = self.rare_record.row(plane)
            row['tries'] = row.get('tries', 0) + 1
            if special_reaction(self.config, RARE) == 'wait':
                row['state'] = 'done'
            self.rare_record.save()

    def rare_week_done(self, plane):
        """
        Args:
            plane (int): Map of the kibo, the character can be on another one

        Returns:
            bool: If this week's star-links of this species are used up, by the record of what APC caught
        """
        from module.base.server_day import server_week
        from tasks.kibo.shiny import ShinyRecord
        week = server_week()
        species = KiboSpecies.instances[RARE_SPOTS[plane][0]] if plane in RARE_SPOTS else None
        # Rows of before 12-22 have the name only
        caught = [row for row in ShinyRecord.for_config(self.config).rows
                  if species is not None and row['status'] == 'caught' and server_week(row['time']) == week
                  and (row.get('species') == species.id or row['name'].endswith((species.cn, species.jp)))]
        logger.attr('RareWeek', f'{species} {len(caught)}/{RARE_WEEK}')
        return len(caught) >= RARE_WEEK

    def rare_min_rate(self):
        """
        Returns:
            float: Percent below which it is weakened before a card flies, 0 to throw at any rate
        """
        return 0. if not self._rare or self._rare_hits_over else float(self.config.SpecialKibo.RareRate)

    def rare_alone(self):
        """
        Returns:
            bool: If a hit can only be at the 珍迹 kibo. Before the first one: its own sign ahead, no HP bar and no
                special kibo on any look, and its plain name on two. After it: its HP bar and no second one. Never a
                level tag of anything else
        """
        if self._rare_share:
            bar = None if self.special_near() else self.rare_bar()
            return bar is not None and self.rare_labels(bar)
        ahead, plain = False, 0
        watched = Timer(RARE_ALONE_SECONDS).start()
        for _ in self.loop(timeout=RARE_PLATE_SECONDS, skip_first=False):
            image = self.device.image
            if self.special_near() or enemy_bars(image):
                return False
            plates = rare_plates(image)
            if not all(sign.is_plain for sign in plates):
                return False
            plain += bool(plates)
            signs = self.sign_markers() or plates
            if signs:
                ahead = any(not sign.side and abs(sign.point[0] - 640) <= RARE_HIT_REACH for sign in signs)
            if watched.reached() and plain >= 2:
                return ahead and self.rare_labels()
        return False

    def rare_labels(self, bar=None):
        """
        Args:
            bar (EnemyBar | None): Its own HP bar, with a level above it

        Returns:
            bool: If every level tag on screen is its own. The 火岩灵 next to it have one without the icon of a kibo
        """
        return all(is_rare_plain(label.name)
                   or bar is not None and abs(label.x - bar.x) <= 40 and 0 <= bar.y - label.y <= 40
                   for label in read_labels(self.device.image))

    def rare_settled(self, seconds):
        """
        Its HP after a hit, whose parts land one after the other.

        Args:
            seconds (float): Within which a part can still land

        Returns:
            float: Share, 0 if its bar is not in sight or does not come to rest
        """
        share, seen = 0., Timer(seconds).start()
        still = Timer(RARE_SETTLE_SECONDS, count=2)
        for _ in self.loop(timeout=RARE_SETTLE_LIMIT):
            bar = self.rare_bar()
            now = bar_share(self.device.image, bar) if bar is not None else 0.
            if not now or abs(now - share) > 0.01:
                share = now
                still.reset()
                if not now and seen.reached():
                    return 0.
                continue
            if seen.reached() and still.reached():
                return share
        return 0.

    def rare_calmed(self):
        """
        Back at it after its fight ended. With its name again it is as before the first hit, its HP may be full: a hit
        needs what the first one needed. With its bar still there the measuring goes on.
        """
        if self._rare_share and rare_plates(self.device.image):
            self._rare_share, self._rare_before = 0., 1.

    def rare_weaken(self):
        """
        A few single hits, each one measured: no skill, no ultimate, no kibo. Once they are over, by a strong one, a
        short bar or anything else that could be hit, only cards are thrown.

        Pages:
            in: page_main
            out: page_main
        """
        for _ in range(RARE_HITS):
            if self._rare_hits >= RARE_HITS_MAX or not self.rare_alone():
                logger.info('[RareWeaken] no more hits, cards only')
                self._rare_hits_over = True
                return
            if not self.is_field_locked_on():
                self.field_tap(FIGHT_LOCKON)
            if self._rare_share:
                # Read again: what landed late belongs to the hit before
                if self.rare_too_low(self.rare_settled(0)):
                    self._rare_hits_over = True
                    return
                self._rare_before = self._rare_share
            self.field_attack(taps=1)
            self._rare_hits += 1
            after = self.rare_settled(RARE_HIT_SECONDS)
            if not after and not self._rare_share and self._special_at is not None and self.rare_alone():
                # It still has its name: the hit did not reach it
                self.goto(Waypoint(self._special_at, threshold=RARE_HIT_METRES, timeout=8))
                continue
            logger.info(f'[RareWeaken] HP {self._rare_before:.0%} -> {after:.0%}')
            if self.rare_too_low(after):
                self._rare_hits_over = True
                return

    def rare_too_low(self, after):
        """
        Args:
            after (float): Share of its HP now, 0 if unreadable: it fled, died, or an effect hides the bar

        Returns:
            bool: If the next hit may be too much, one twice as strong as the strongest so far
        """
        self._rare_share = after or self._rare_share
        self._rare_strongest = max(self._rare_strongest, self._rare_before - after)
        return not after or self._rare_strongest > RARE_HIT_SHARE \
            or after <= max(RARE_LOW_SHARE, self._rare_strongest * 2 + 0.05)

    """
    Entry
    """

    def special_wait(self, kind):
        self.special_report('seen', kind, ('APC 已停下，等你上线处理', 'stopped, waiting for you'))
        raise RequestHumanTakeover('附近有特殊奇波，按设置停下等玩家处理 / Special kibo near, stopped for the player')

    def special_reactions(self):
        """
        Returns:
            set[str]: What the player chose for the three kinds with a marker
        """
        return {special_reaction(self.config, kind) for kind in ('OffColor', 'Flash', 'StarColor')}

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
        if sight is None:
            seen = 'called without a sight'
        elif sight.marker is None:
            seen = 'seen on the minimap'
        else:
            seen = f'seen by its {type(sight.marker).__name__}'
        self.special_steps_clear(seen)
        self._special_plate = None
        self._special_at = self._special_seen = self._special_icon = None
        self._special_height = 0.
        self._special_side = 0
        self.special_name = ''
        self.special_place = None
        self.special_shot = self.special_frame('marker')
        every = self.special_reactions()
        if every == {'notify'}:
            self.special_face()
            zh, en = self.special_place or ('', '')
            self.special_report('seen', '', (
                (f'它在{zh}。' if zh else '') + '只提醒，没有靠近，也没有攻击',
                (f'it is {en}; ' if en else '') + 'only told you, not approached, not attacked'))
            return 'left'
        if every == {'wait'}:
            self.special_wait('')
        self._special_over = False
        try:
            self._special_limit = Timer(self.config.SpecialKibo.CatchMinutes * 60).start()
            self._special_guess = sight is not None and sight.on_rim
            self.special_follower_away()
            marker = self.special_approach(sight.position if sight is not None else None)
            gone = rested = False
            fights = 0
            while marker is None:
                if self._special_limit.reached():
                    break
                if self.is_special_hidden():
                    # A fight hides it
                    fights += 1
                    if fights >= LOST_LOOKS:
                        break
                    self.special_withdraw()
                elif not rested and self.special_tired():
                    rested = True
                    self.special_withdraw()
                else:
                    gone = self.special_gone()
                    if gone:
                        break
                    logger.info('Special kibo: still here, once more')
                marker = self.special_approach()
            if marker is None:
                zh, en = self.special_place or ('', '')
                if gone:
                    action = '标记出现过，走过去没有找到', 'its marker showed, not found there'
                else:
                    action = (f'它还在，在{zh}，走不过去，没有抓到' if zh else '它还在附近，走不过去，没有抓到',
                              f'it is still there, {en}, no way to it, not caught' if en
                              else 'it is still near, no way to it, not caught')
                self.special_report('left', '', action)
                return 'left'
            self.special_name = self.special_name_here(marker)
            if not special_kind(self.special_name) and len(every) > 1:
                # The player chose by the kind: one more look, from another side
                again = self.special_approach(around=True)
                marker = again or marker
                self.special_name = self.special_name_here(again)
            kind = special_kind(self.special_name)
            self.special_shot = self.special_frame(kind.lower() or 'unread') or self.special_shot
            logger.attr('SpecialKibo', f'{kind or "?"} {self.special_name!r}')
            reaction = special_reaction(self.config, kind)
            if reaction == 'wait':
                self.special_wait(kind)
            if reaction != 'catch':
                self.special_report('seen', kind, ('只提醒，没有攻击', 'only told you, not attacked') if kind else (
                    '看不清是异色、闪光还是星彩，所以只提醒，没有攻击',
                    'its kind could not be read, so only told you, not attacked'))
                return 'left'
            self.special_report('seen', kind, ('正在用星结卡抓，绝不攻击', 'catching it with cards, never attacked')
                                if self.special_name else (
                '名字看不清，按特殊奇波处理：正在用星结卡抓，绝不攻击',
                'its name could not be read, taken as a special one: catching it with cards, never attacked'))
            result = self.special_catch(marker, kind)
            return self.special_result(result, kind)
        finally:
            self.special_end()

    def rare_run(self, position, counted=False):
        """
        React to a 珍迹 kibo known near: its mark on the big map, or its marker on the HUD.

        Args:
            position (tuple[float, float] | None): World (x, z), None if only its marker or its plate was seen
            counted (bool): If rare_count() was called for this try

        Returns:
            str: As special_run()
        """
        logger.hr('珍迹奇波', level=1)
        self.special_steps_clear('珍迹 known near' if position is not None else '珍迹 seen by its marker or plate')
        self._special_plate = None
        self._special_at = None
        self._special_guess = False
        self._special_side = 0
        plane = self.minimap.plane
        if plane in RARE_SPOTS:
            self.special_name = KiboSpecies.instances[RARE_SPOTS[plane][0]].cn
        reaction = special_reaction(self.config, RARE)
        if reaction != 'notify' and not counted:
            self.rare_count(plane)
        if reaction == 'wait':
            self.special_wait(RARE)
        if reaction != 'weaken':
            self.special_report('seen', RARE, ('只提醒，没有靠近，也没有攻击',
                                               'only told you, not approached, not attacked'))
            return 'left'
        if self.rare_week_done(plane):
            self.special_report('left', RARE, ('这周的两只已经抓完了，没有动手',
                                               'the two of this week are caught, left alone'))
            return 'left'
        self._special_over = False
        try:
            self._rare = True
            self._special_limit = None
            self.special_follower_away()
            self._rare_hits = self._rare_share = self._rare_strongest = 0
            self._rare_before = 1.
            if position is not None:
                self.world_goto(plane, position, threshold=CATCH_METRES + 2, height=rare_height(plane, position),
                                allow_teleport=False)
            if self.special_approach(position) is None:
                self.special_report('left', RARE, ('走到标记处没有看到它，没有攻击',
                                                   'not seen at its mark, not attacked'))
                return 'left'
            self.special_shot = self.special_frame('rare')
            beatable = self.rare_beatable()
            if beatable is False:
                self.special_report('left', RARE, ('它比队伍等级高太多，没有动手',
                                                   'too far above the level of the team, left alone'))
                return 'left'
            self._rare_hits_over = beatable is None
            self.special_report('seen', RARE, ('正在抓：成功率够就直接星结，不够才先打残',
                                               'catching it with cards, weakened first if the rate is too low'))
            result = self.special_catch(None, RARE)
            if result == 'special':
                self._rare = False
                return self.special_run()
            if result == 'caught' and self.caught_kibo is None and plane in RARE_SPOTS:
                # Its notice was not read (12-22), the lock panel had the number
                record = self.kibo_catch_record()
                record.set(RARE_SPOTS[plane][0], (self.aim_progress or 0) + 1)
                record.save()
            if result == 'caught' and self.caught_kibo is not None and self.caught_kibo.id == self.rare_species:
                self.rare_record.row(plane)['state'] = 'done'
                self.rare_record.save()
            return self.special_result(result, RARE)
        finally:
            self._rare = False
            self.special_end()

    def special_result(self, result, kind):
        actions = {
            'caught': ('已用星结卡抓到', 'caught with a star-link card'),
            'gone': ('它不见了，没有抓到', 'it is gone, not caught'),
            'no_card': ('星结卡用到保留数量了，没有抓到，它可能还在原地',
                        'down to the cards kept back, not caught, it may still be there'),
            'box_full': ('奇波小屋满了，没有抓到，它可能还在原地',
                         'the kibo box is full, not caught, it may still be there'),
            'knocked': ('它每次都把星结打断，没有抓到，它可能还在原地',
                        'it broke off every star-link, not caught, it may still be there'),
            'weak': ('队伍血量太低，没能恢复，没有抓到，它可能还在原地',
                     'the team is too low and could not be healed, not caught, it may still be there'),
            'limit': ('用掉的星结卡到设置的上限了，没有抓到，它可能还在原地',
                      'as many cards thrown as you set, not caught, it may still be there'),
            'left': ('试了很多次没有抓到，它可能还在原地', 'many tries, not caught, it may still be there'),
        }
        if result not in ('caught', 'gone') and self.special_place:
            (zh, en), place = actions[result], self.special_place
            actions[result] = f'{zh}（{place[0]}）', f'{en} ({place[1]})'
        if result == 'caught' and self.caught_name:
            # Its showcase tells the kind, 「星彩棕木鹿」; the plate of one that fights has no name
            self.special_name = self.caught_name
            kind = kind or special_kind(self.caught_name)
        elif result == 'caught' and not self.special_name:
            actions[result] = '已用星结卡抓到，名字看不清', 'caught with a star-link card, its name could not be read'
        self.special_report('caught' if result == 'caught' else 'left', kind, actions[result])
        self._special_over = result in ('caught', 'gone')
        return result if result in ('caught', 'gone') else 'left'

    def special_end(self):
        logger.attr('SpecialSteps', ' > '.join([*self._special_steps, 'over' if self._special_over else 'left']))
        self.kibo_card_stock().save()
        if not self.kibo_follower_was_out:
            return
        if self._special_over and self.is_in_main():
            # Its throws, or the fight around it, hid the marker of another one until now
            self._special_fight_at = time.time()
            self.follower_set(True)
        else:
            self.follower_later()
