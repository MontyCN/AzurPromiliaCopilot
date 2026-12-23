"""
KiboRare: look for the 珍迹 kibo of the open world, 星云伊欧 on 新芽山谷 and 绒心布里尼 on 弗利斯城邦.

One a map stands at one of a few points of the game data (RARE_SPOTS), a new one on Mondays and Thursdays at the daily
reset. While there is one the big map shows a notice with its icon, without a place. The client learns its place, and
the big map and the minimap mark it, only within RARE_SPOTS' metres of it: so the points are visited one after the
other, those next to a teleport first. From each the HUD is looked at, where a kibo within some 36 m has a marker
(rare_markers) or its plate, and the big map. The player's arrow and the icons of bosses cover parts of the mark there,
always when she stands next to it (12-22), so a part of it is enough. The notice is gone once the kibo is caught. What
is done with a kibo that is found is the player's setting SpecialKibo.Rare (tasks/kibo/special_catch.py rare_run).

A point that was looked at stays empty until the next refresh, the search goes on where the last run ended.
"""
import math
import os
import time
from functools import lru_cache
from itertools import chain

import cv2
import numpy as np
from alasio.base.scheduler.task_entry import alasio_task
from alasio.ext import env
from alasio.logger import logger

from assets.map.bigmap.asset import BIGMAP_RARE_CARD
from module.base.imread import imread
from module.turns import TurnLimit, time_up, turn_delay
from tasks.kibo.farm import WALK_TRIES
from tasks.kibo.hunt import usable_landings
from tasks.kibo.keywords import KiboSpecies
from tasks.kibo.keywords.rare_spot import RARE_SPOTS
from tasks.kibo.marker import RARE_ICON
from tasks.kibo.special import RARE, special_reaction
from tasks.kibo.special_catch import RARE_SPOT_METRES, SpecialKiboCatch, rare_height
from tasks.map.bigmap.bigmap import MAP_TAP_AREA
from tasks.map.keywords import MapPlane, Teleport

# Metres to a point from where its kibo is surely in the client's range: it roams a little around the point
LOOK_METRES = 90.
# The mark on the big map: its icon, its size there as a share of the texture, and the share of it without the tip.
# Halves of it are compared: 0.89 at least for the best one with it, twice half covered, 0.64 at most on 30 views
# without
MARK_SCALES = (0.62, 0.66)
MARK_ROUND = 0.84
MARK_SIMILARITY = 0.75
# Runs that may fail to reach a point
POINT_TRIES = 2
# A notice that comes late: frames without it before it counts as missing
CARD_SECONDS = 2.5


@lru_cache(maxsize=1)
def _mark_halves():
    """
    Returns:
        list[tuple]: (RGB, mask, (dx, dy) from its corner to the centre of the icon) of the halves of the mark
    """
    icon = imread(os.path.join(str(env.PROJECT_ROOT), RARE_ICON), cv2.IMREAD_UNCHANGED)
    icon = cv2.cvtColor(icon, cv2.COLOR_BGRA2RGBA)
    out = []
    for scale in MARK_SCALES:
        small = cv2.resize(icon, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        rows, cols = int(small.shape[0] * MARK_ROUND), small.shape[1]
        for y1, y2, x1, x2 in ((0, rows // 2, 0, cols), (rows // 2, rows, 0, cols),
                               (0, rows, 0, cols // 2), (0, rows, cols // 2, cols)):
            part = small[y1:y2, x1:x2]
            out.append((np.ascontiguousarray(part[..., :3]), (part[..., 3] > 200).astype(np.uint8),
                        (cols / 2 - x1, rows / 2 - y1)))
    return out


def map_mark(image, area):
    """
    The mark of a 珍迹 kibo on the big map, also half covered.

    Args:
        image (np.ndarray): Big map, RGB 1280x720
        area (tuple[int, int, int, int]): Where to look

    Returns:
        tuple[float, tuple[float, float]]: Similarity of its best half and the centre of the icon on screen
    """
    x1, y1, x2, y2 = area
    window = image[y1:y2, x1:x2]
    best = (0., (0., 0.))
    for part, mask, (dx, dy) in _mark_halves():
        if window.shape[0] < part.shape[0] or window.shape[1] < part.shape[1]:
            continue
        result = cv2.matchTemplate(window, part, cv2.TM_CCOEFF_NORMED, mask=mask)
        result[~np.isfinite(result) | (result > 1.01)] = 0
        _, score, _, (x, y) = cv2.minMaxLoc(result)
        if score > best[0]:
            best = (float(score), (x1 + x + dx, y1 + y + dy))
    return best


def rare_order(points, landings):
    """
    Args:
        points (tuple): ((x, height, z), ...)
        landings (iterable[Teleport]): Usable ones of the map

    Returns:
        list[tuple[int, float]]: (index, metres to go from the nearest landing until the point is in range), the
            shortest first; points without a landing are left out
    """
    landings = list(landings)
    if not landings:
        return []
    out = []
    for index, (x, _, z) in enumerate(points):
        metres = min(math.dist((x, z), t.landing[:2]) for t in landings)
        out.append((index, max(metres - LOOK_METRES, 0.)))
    return sorted(out, key=lambda row: (row[1], row[0]))


class KiboRare(SpecialKiboCatch):
    # Its search sees a 异色 / 闪光 / 星彩 kibo on the way as any other task does. rare_run() does not look
    SPECIAL_WATCH = True

    def is_rare_kibo(self):
        # The walks of the other tasks go by the census, this one searches itself
        return False

    def rare_card(self, plane):
        """
        Returns:
            bool | None: If the big map of `plane` tells of a 珍迹 kibo, None if the map does not open

        Pages:
            in: Any
            out: page_bigmap
        """
        if not self.bigmap_plane_set(MapPlane.find(plane)):
            return None
        for _ in self.loop(timeout=CARD_SECONDS, skip_first=False):
            if self.appear(BIGMAP_RARE_CARD):
                return True
        return False

    def rare_mark(self, plane, position):
        """
        Look on the big map around a point for the mark of the kibo.

        Args:
            plane (int):
            position (tuple[float, float]): World (x, z)

        Returns:
            tuple[float, float] | None: Where it stands

        Pages:
            in: Any
            out: page_bigmap
        """
        if not self.bigmap_plane_set(MapPlane.find(plane)):
            return None
        # Zoomed out to 15 % the mark is not drawn
        at = self.bigmap_goto(position, allow_zoom_out=False)
        if at is None:
            return None
        reach = RARE_SPOT_METRES * self.view.px_per_m
        area = (int(max(at[0] - reach, MAP_TAP_AREA[0])), int(max(at[1] - reach, MAP_TAP_AREA[1])),
                int(min(at[0] + reach, MAP_TAP_AREA[2])), int(min(at[1] + reach, MAP_TAP_AREA[3])))
        for _ in self.loop(timeout=CARD_SECONDS, skip_first=False):
            score, point = map_mark(self.device.image, area)
            if score >= MARK_SIMILARITY:
                logger.info(f'[KiboRare] mark on the big map at ({point[0]:.0f}, {point[1]:.0f}), {score:.2f}')
                return self.view.world(*point)
        return None

    def rare_hud(self, plane, position):
        """
        Look on the HUD for the marker or the plate of the kibo: off screen its marker waits at the edge.

        Args:
            plane (int):
            position (tuple[float, float]): World (x, z) of the point it would stand at

        Returns:
            tuple[float, float] | None: Where it stands, the point itself if only its direction is known

        Pages:
            in: page_main
            out: page_main
        """
        self._rare, self._special_at = True, None
        try:
            sign = self.special_sign(seconds=CARD_SECONDS)
            if sign is None:
                return None
            self.special_locate(sign)
        finally:
            self._rare = False
        logger.info(f'[KiboRare] sign on the HUD: {sign}')
        return self._special_at or position

    def rare_landings(self, plane):
        """
        Returns:
            list[Teleport]: Landings of a map that can be used
        """
        return usable_landings(Teleport.instances.values(), self.collect_locked(), (plane,)).get(plane, [])

    def rare_point_open(self, plane, index):
        """
        Returns:
            bool: If a point is still to be looked at before the next refresh
        """
        row = self.rare_record.row(plane)
        return index not in row['visited'] and row['failed'].count(index) < POINT_TRIES

    def rare_search(self, plane, limit):
        """
        Visit the points of a map until the mark shows.

        Args:
            plane (int):
            limit (Timer): No new point after it

        Returns:
            tuple[float, float] | None: Where the kibo stands. None with state 'none' if it is at no point,
                with state 'seen' if points are left

        Pages:
            in: Any
            out: Any
        """
        record = self.rare_record
        row = record.row(plane)
        points = RARE_SPOTS[plane][3]
        order = rare_order(points, self.rare_landings(plane))
        given_up = record.given_up(plane)
        # A walk given up once has its second one after the other points
        again = (point for point in order if given_up.count(point[0]) == 1)
        for index, metres in chain(order, again):
            if not self.rare_point_open(plane, index) or given_up.count(index) >= WALK_TRIES:
                continue
            if time_up(limit):
                logger.info(f'[KiboRare] time is up, {len(row["visited"])} of {len(points)} points looked at')
                return None
            x, height, z = points[index]
            logger.hr(f'Rare kibo point {index + 1} / {len(points)}', level=2)
            logger.info(f'({x:.0f}, {z:.0f}), {metres:.0f} m from a landing until it is in range')
            # Taken back below: a walk that ends in an error counts as one that failed
            row['failed'].append(index)
            record.save()
            reached = self.kibo_goto(plane, (x, z), threshold=LOOK_METRES, height=height)
            here = self.minimap.position
            # A walk that gives up close by is near enough to look (12-22: twice, once 11 m from the kibo)
            if not reached and (here is None or math.dist(here, (x, z)) > LOOK_METRES):
                logger.warning(f'[KiboRare] point {index + 1} not reached')
                if self.walk_given_up:
                    given_up.append(index)
                    if given_up.count(index) < WALK_TRIES:
                        # The host or something in the way, not one of the tries of the refresh
                        row['failed'].remove(index)
                    record.save()
                continue
            row['failed'].remove(index)
            at = self.rare_hud(plane, (x, z)) or self.rare_mark(plane, (x, z))
            row['visited'].append(index)
            if at is not None:
                logger.warning(f'[KiboRare] found at ({at[0]:.0f}, {at[1]:.0f})')
                row.update(state='found', position=[round(v, 1) for v in at])
                record.save()
                return at
            record.save()
        if not any(self.rare_point_open(plane, index) for index, _ in order):
            row['state'] = 'none'
            record.save()
        return None

    def rare_visit(self, plane, limit):
        """
        One map: the notice, the search if the player wants it, the kibo.

        Args:
            plane (int):
            limit (Timer):

        Returns:
            bool: If points are left for another run today

        Pages:
            in: Any
            out: Any
        """
        record = self.rare_record
        row = record.row(plane)
        if row['state'] == 'none' or record.is_over(plane):
            return False
        cn = MapPlane.find(plane).cn
        self.special_name = KiboSpecies.instances[RARE_SPOTS[plane][0]].cn
        card = self.rare_card(plane)
        logger.attr('KiboRare', f'{cn}: {"unknown" if card is None else "here" if card else "none"}')
        if not card:
            if card is False and row['state']:
                # It was here: caught by the player, or defeated. The next one comes with the refresh
                self.rare_done(row)
            return False
        search = self.config.KiboRare.Search == 'search'
        if search and self.rare_week_done(plane):
            search = False
        # Nothing of the kibo of the map before; one of an earlier run is counted already (KiboShinySeen)
        self.special_shot, self._special_seen_saved = '', bool(row['state'])
        if not row['state']:
            row['state'] = 'seen'
            record.save()
            self.special_report('seen', RARE, (
                f'它在{cn}出现了，' + ('正在找它' if search else '没有去找它'),
                f'it is somewhere in {cn}, ' + ('looking for it' if search else 'not looking for it')), plane=plane)
        if not search:
            return False
        at = row['position'] if row['state'] == 'found' else self.rare_search(plane, limit)
        if at is None:
            if row['state'] == 'none':
                seen, points = len(row['visited']), len(RARE_SPOTS[plane][3])
                self.special_report('left', RARE, (
                    f'{cn}的 {points} 个出没地点看过 {seen} 个，没有找到它',
                    f'looked at {seen} of its {points} places in {cn}, not found'), plane=plane)
                return False
            # Those the walks were given up to twice have their next try tomorrow
            given_up = record.given_up(plane)
            return any(self.rare_point_open(plane, index) and given_up.count(index) < WALK_TRIES
                       for index, _ in rare_order(RARE_SPOTS[plane][3], self.rare_landings(plane)))
        self.rare_count(plane)
        self.world_goto(plane, at, threshold=15., height=rare_height(plane, at))
        with self.special_watch_off():
            result = self.rare_run(tuple(at), counted=True)
        logger.attr('KiboRare', result)
        # Without the notice it is caught or defeated. With it the kibo is still there, whatever the throws said
        if self.rare_card(plane) is False or special_reaction(self.config, RARE) != 'weaken':
            self.rare_done(row)
        return False

    def rare_done(self, row):
        """
        Nothing more to do on a map until the next refresh
        """
        row['state'] = 'done'
        self.rare_record.save()

    @alasio_task('KiboRare')
    def run(self):
        """
        Pages:
            in: Any
            out: page_main
        """
        config = self.config.KiboRare
        limit = TurnLimit(self.config, config.TimeLimit * 60).start()
        started = time.time()
        more = False
        self.ui_goto_main()
        for plane in RARE_SPOTS:
            if more and time_up(limit):
                break
            more |= self.rare_visit(plane, limit)
        self.ui_goto_main()
        logger.info(f'[KiboRare] {time.time() - started:.0f} s')
        if more:
            turn_delay(self.config, more=True)
        else:
            self.config.task_delay(server_update=True)
