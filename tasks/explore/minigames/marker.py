"""Verify the completion tick on a specific, unscored exploration tent."""
import math

import cv2
import numpy as np

from assets.explore.marker.asset import MG_MARKER_COMPLETE, MG_MARKER_PENDING
from module.base.button import get_button
from module.base.lang import game_lang
from tasks.map.minimap.radar import MIN_RADAR_RADIUS_PX, RADAR_SPECS
from tasks.map.resource.const import MINIMAP_CENTER, MINIMAP_CENTER_OFFSET
from tasks.map.resource.resource import load_map


def _tick(face):
    """The lower-right corner changes from a white tent leg to a green tick in a dark disc."""
    red, green, blue = np.moveaxis(face[12:21, 9:17].astype(np.int16), 2, 0)
    dark = max(green[1:4, 3:7].mean(), green[7:9, 4:7].mean())
    bright = ((green > 145) & (green - red > 18) & (green - blue > 3) & (green > dark + 25))
    # Both arms of the tick must be lighter than the disc. PL10179 before and
    # after opening: the white leg occupies 70% and 0% of the upper patch.
    white = np.mean(green[1:5, 1:7] > 205)
    if (dark <= 142 and white < .21 and bright[4:7, 2:8].sum() >= 4
            and bright[4:6, 5:8].any() and bright[5:7, 2:5].any()
            and green[4:6, 5:8].max() >= dark + 40 and green[5:7, 2:5].max() >= dark + 40):
        return True
    if white >= .42 and green[1:4, 3:7].mean() > 166:
        return False
    return None


def _classify(crop, *, below=False):
    """Allow two pixels of minimap rounding, never search the rest of the map."""
    if (crop.shape != (25, 21, 3) or (crop.max(axis=2) < 45).mean() > .20):
        return None
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    best = []
    for asset in (MG_MARKER_COMPLETE, MG_MARKER_PENDING):
        scores = [cv2.matchTemplate(gray, t.image_luma, cv2.TM_CCOEFF_NORMED)
                  for t in get_button(asset).templates]
        _, score, _, (x, y) = cv2.minMaxLoc(np.maximum.reduce(scores))
        best.append((score, x, y))
    checked, pending = best
    if below and checked[0] < .79:
        # PL10164: from the eastern cliff, a white downward arrow
        # replaces the tent's lower edge. Keep the two-pixel search
        # and verify the tick separately from the changed silhouette.
        from assets.explore.marker_lower.asset import MG_MARKER_LOWER_TICK

        stamp = get_button(MG_MARKER_LOWER_TICK).templates[0].image_luma
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(gray, stamp, cv2.TM_CCOEFF_NORMED))
        if score >= .91 and score - pending[0] >= .12:
            checked = score, x, y
    if max(checked[0], pending[0]) < .79 or abs(checked[0] - pending[0]) < .06:
        return None
    expected = checked[0] > pending[0]
    _, x, y = checked if expected else pending
    face = crop[y:y + 21, x:x + 17]
    if _tick(face) != expected:
        return None
    # Verify the tick pattern independently of the much larger white tent.
    area = np.s_[12:21, 9:17]
    patch = gray[y:y + 21, x:x + 17][area]
    asset = MG_MARKER_COMPLETE if expected else MG_MARKER_PENDING
    score = max(cv2.matchTemplate(patch, t.image_luma[area], cv2.TM_CCOEFF_NORMED)[0, 0]
                for t in get_button(asset).templates)
    return expected if score >= .62 else None


def completed_marker(image, fix, spec, *, scored=False):
    """True for a checked tent, False for a clear unmarked tent, None without positive evidence.

    Scored (starred) challenges are left out unless `scored`: what their tick means for the
    stars is not established; log_marker_tick reads it for diagnosis only.
    """
    if (game_lang() != 'cn' or (spec.is_three_star and not scored) or spec.plane not in (100000, 101000)
            or getattr(image, 'shape', ()) != (720, 1280, 3)
            or fix is None or fix.plane != spec.plane or not fix.local or fix.position is None
            or not (fix.similarity >= .68 and fix.inlier >= .42)):
        return None
    mp = load_map(spec.plane)
    u, v = mp.world_to_image(*spec.pos[:2])
    pu, pv = mp.world_to_image(*fix.position[:2])
    dx, dy = u - pu, v - pv
    if not MIN_RADAR_RADIUS_PX <= math.hypot(dx, dy) <= RADAR_SPECS['minigame'][2]:
        return None
    x = round(MINIMAP_CENTER[0] + MINIMAP_CENTER_OFFSET[0] + dx)
    y = round(MINIMAP_CENTER[1] + MINIMAP_CENTER_OFFSET[1] + dy)
    below = (spec.id == 10164 and spec.type == 9 and spec.plane == 100000
             and math.dist(fix.position, (384., -323.)) <= 3.)
    return _classify(image[y - 12:y + 13, x - 10:x + 11], below=below)


class MarkerConfirmation:
    """Keep one instance per site. Supply fresh, successive world HUD frames."""

    def __init__(self, spec):
        self.spec = spec
        self.previous = None

    def observe(self, image, fix, *, scored=False):
        value = completed_marker(image, fix, self.spec, scored=scored)
        previous = self.previous
        self.previous = (value, tuple(fix.position)) if value is not None else None
        if previous and value is previous[0] and math.dist(previous[1], fix.position) <= .45:
            return value
        return None


def _step_out(ui, spec, here, preferred):
    """
    The point 18 m from the tent to read its tick from: the clearest of 8 bearings, `preferred` when it is clear.

    Live 12-19 09:35:52-36:19 12040 (run 15): the step out went 18 m north into the herd's field (17 fence posts),
    the walk back stuck at the fences and the round started away from its stop. A bearing counts when its straight
    line from `here` keeps 2 m from every fence, post and rail of the challenge and the walk grid finds no water,
    cliff or blocked cell on it.
    """
    props = [spec.object_world_pos(o)[:2] for o in spec.objects_by_spawner(6040750, 6021850, 6040801, 6040810, 6040808)]
    walk = ui.nav_walk(spec.plane) if hasattr(ui, 'nav_walk') else None

    def point(bearing):
        a = math.radians(bearing)
        return spec.pos[0] + 18. * math.sin(a), spec.pos[1] + 18. * math.cos(a)

    def clearance(end):
        dx, dz = end[0] - here[0], end[1] - here[1]
        length = max(math.hypot(dx, dz), .01)
        gaps = []
        for px, pz in props:
            t = max(0., min(1., ((px - here[0]) * dx + (pz - here[1]) * dz) / length ** 2))
            gaps.append(math.hypot(px - here[0] - t * dx, pz - here[1] - t * dz))
        if walk is not None:
            line = walk.line(here, end)
            if getattr(line, 'water', False) or getattr(line, 'steep', False) or getattr(line, 'is_blocked', False):
                return -1.
        return min(gaps, default=math.inf)

    candidates = [preferred + k * 45. for k in (0, 1, -1, 2, -2, 3, -3, 4)]
    scored = [(clearance(point(b)), -i, b) for i, b in enumerate(candidates)]
    clear = [row for row in scored if row[0] >= 2.]
    best = clear[0] if clear else max(scored)
    return (*point(best[2]), None)


def log_marker_tick(ui, spec, when, *, back=False, walk=True):
    """Log the challenge tent's tick: whether the game already counts this challenge as done.

    The 探索度 panel only has region totals; the tick tells a single challenge apart. The radar
    only shows the tent 16.5-50 px from the arrow (11.5-35 m on 新芽山谷, 13.7-41 m on 弗利斯城邦),
    so from the stop beside it the tick is unreadable: step out to 18 m first, and with
    `back` return to where we stood. Logs True / False / None (no clear view).
    """
    from alasio.base.timer import Timer
    from alasio.logger import logger

    def read():
        confirm = MarkerConfirmation(spec)
        for _ in ui.loop(skip_first=False, timeout=Timer(2.5, count=5)):
            image = ui.device.image
            value = confirm.observe(image, ui.minimap.update(image, rotation=False), scored=True)
            if value is not None:
                return value
        return None

    here = ui.minimap.position
    value = None
    if here is not None:
        gap = math.dist(here, spec.pos[:2])
        if 18. <= gap <= 30.:
            value = read()
        elif walk:
            dx, dz = (here[0] - spec.pos[0], here[1] - spec.pos[1]) if gap > .5 else (0., 1.)
            out = _step_out(ui, spec, here, math.degrees(math.atan2(dx, dz)))
            if ui._mg_move_to(spec.plane, out, threshold=2.5, allow_fly=False, timeout=12.):
                value = read()
            if back:
                # Live 12-19 20:48:27 12040: back within 1.5 m left the player 1.2 m off the stop and the precise
                # Guagua approach (0.4 m) refused. Walk back onto the spot the tick was taken from.
                ui._mg_move_to(spec.plane, (*here, None), threshold=.35, allow_fly=False, speed='walk', timeout=15.)
    logger.info(f'T{spec.type:02d} pl={spec.id}: marker done {when}: {value}')
    return value
