"""
Minimap unfinished-exploration icon detection (`world_filter_mark` `specialType = 2`).

In Azur Promilia, unfinished open-world exploration nodes are hidden on the big map (`screeningShow = 0`),
but draw crisp white markers on the HUD minimap (`1280x720`, north-up fixed scale) within radar range and
vanish immediately once completed:
- `MapMarkerType_23` (`id=9802`, `tex_icon_mapnode_playable_02.png`): all 3 puzzle kinds
  (`kibo_puzzle`, `spirit_puzzle`, `creature_puzzle`), active from Exploration Level 1 (`aoiHeight = False`).
- `MapMarkerType_22` (`id=9801`, `tex_icon_mapnode_playable_01.png`): `minigame` (`探索挑战`), active from Level 1.
- `MapMarkerType_25` (`id=9803`, `tex_icon_mapnode_wumi.png`): `wumi` (`乌咪`), active from Level 1.
- `MapMarkerType_90` (`id=9805`, `tex_icon_mapnode_oculus.png`): `astraxiom` (`星律`, `aoiRange = 30m`,
  passive radar unlocked at regional Exploration Level 5 `explore_map_reward.scan = 1`).

During approach (`16.5 <= r_px <= 52.0`, outside the centre player arrow `ARROW_RADIUS = 11` and inside the
opaque minimap disc `POSITION_RADIUS = 64`), comparing the live minimap pixels at the target's projected
minimap coordinate against both the clean base map texture (`MapImage.image`) and the alpha-composited
`MapMarkerType` template determines whether the target is still unfinished (`True`) or already cleared (`False`)
in ~0.1 ms per frame — eliminating blind-casting on already-solved puzzles and preventing false-`DONE` marks
when an unfinished node fails to trigger.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Optional, Tuple

import cv2
import numpy as np

from alasio.ext import env

from module.base.imread import imread
from tasks.map.keywords import (
    MapMarkerType_22,
    MapMarkerType_23,
    MapMarkerType_25,
    MapMarkerType_90,
)
from tasks.map.resource.const import MINIMAP_CENTER, MINIMAP_CENTER_OFFSET
from tasks.map.resource.resource import load_map

# (MapMarkerType, rendered scale on 1280x720 minimap, max reliable radius in minimap pixels)
RADAR_SPECS = {
    'puzzle': (MapMarkerType_23, 0.427, 52.0),
    'kibo_puzzle': (MapMarkerType_23, 0.427, 52.0),
    'spirit_puzzle': (MapMarkerType_23, 0.427, 52.0),
    'creature_puzzle': (MapMarkerType_23, 0.427, 52.0),
    'minigame': (MapMarkerType_22, 0.427, 50.0),
    'wumi': (MapMarkerType_25, 0.427, 52.0),
    'astraxiom': (MapMarkerType_90, 0.360, 44.0),
}

# Categories whose minimap icons are always active from Exploration Level 1 (so confirmed absence = already completed).
# `astraxiom` unlocks passive minimap radar at Exploration Level 5 (`scan = 1`), so `True` is authoritative while
# absence on < Lv.5 regions is treated conservatively (`None`).
RADAR_ALWAYS_ON_KINDS = frozenset({
    'puzzle',
    'kibo_puzzle',
    'spirit_puzzle',
    'creature_puzzle',
    'minigame',
    'wumi',
})

# Keep clear of the centre player arrow (`ARROW_RADIUS = 11` + icon half-size ~5.5 px)
MIN_RADAR_RADIUS_PX = 16.5
ICON_TINT = 0.94


@lru_cache(maxsize=8)
def _load_radar_template(icon_rel_path: str, scale: float, pad: int = 2) -> Tuple[np.ndarray, np.ndarray]:
    full = f'{env.PROJECT_ROOT}/{icon_rel_path}'
    raw = imread(full, cv2.IMREAD_UNCHANGED)
    if raw is None or raw.ndim != 3 or raw.shape[2] < 4:
        raise FileNotFoundError(full)
    rgba = cv2.cvtColor(raw, cv2.COLOR_BGRA2RGBA)
    nw = max(4, int(round(rgba.shape[1] * scale)))
    nh = max(4, int(round(rgba.shape[0] * scale)))
    rs = cv2.resize(rgba, (nw, nh), interpolation=cv2.INTER_AREA)
    trgb = np.zeros((nh + 2 * pad, nw + 2 * pad, 3), dtype=np.float32)
    ta = np.zeros((nh + 2 * pad, nw + 2 * pad), dtype=np.float32)
    trgb[pad:pad + nh, pad:pad + nw] = rs[:, :, :3].astype(np.float32)
    ta[pad:pad + nh, pad:pad + nw] = rs[:, :, 3].astype(np.float32) / 255.0
    return trgb, ta


def minimap_check_target_icon(
    image: Optional[np.ndarray],
    plane: int,
    player_pos: Optional[Tuple[float, float]],
    target_pos: Optional[Tuple[float, float]],
    kind: str,
    search: int = 3,
) -> Optional[bool]:
    """
    Check whether an unfinished exploration marker of `kind` is drawn at `target_pos` on the live HUD minimap.

    Returns:
        True: Unfinished exploration icon confirmed present at `target_pos`.
        False: Clean base-map terrain confirmed at `target_pos` (target already completed in-game).
        None: Outside the unoccluded `[16.5, max_r]` minimap annulus, unexplored fog, low-contrast snow,
              overlapping third-party marker, or unsupported category.
    """
    spec = RADAR_SPECS.get(kind)
    if spec is None or image is None or player_pos is None or target_pos is None or not plane:
        return None
    if image.ndim != 3 or image.shape[0] < 210 or image.shape[1] < 230:
        return None
    try:
        mp = load_map(int(plane))
    except Exception:
        return None

    marker_type, scale, max_r_px = spec
    if not marker_type.icon_files:
        return None
    u0, v0 = mp.world_to_image(float(player_pos[0]), float(player_pos[1]))
    u, v = mp.world_to_image(float(target_pos[0]), float(target_pos[1]))
    dx = u - u0
    dy = v - v0
    r_px = math.hypot(dx, dy)
    if not (MIN_RADAR_RADIUS_PX <= r_px <= max_r_px):
        return None

    sx = int(round(MINIMAP_CENTER[0] + MINIMAP_CENTER_OFFSET[0] + dx))
    sy = int(round(MINIMAP_CENTER[1] + MINIMAP_CENTER_OFFSET[1] + dy))
    iu = int(round(u))
    iv = int(round(v))

    trgb, ta = _load_radar_template(marker_type.icon_files[0], scale)
    th, tw = ta.shape
    hh, hw = th // 2, tw // 2
    mh, mw = mp.image.shape[:2]
    ih, iw = image.shape[:2]
    margin_y = hh + search + 1
    margin_x = hw + search + 1
    if not (margin_x <= sx < iw - margin_x and margin_y <= sy < ih - margin_y):
        return None
    if not (margin_x <= iu < mw - margin_x and margin_y <= iv < mh - margin_y):
        return None

    # Skip unexplored black fog-of-war on the minimap
    center_sc = image[sy - hh:sy - hh + th, sx - hw:sx - hw + tw]
    if float((center_sc.max(axis=2) < 45).mean()) > 0.20:
        return None

    a3 = ta[:, :, None]
    fg = ta > 0.45
    bg_ring = ta < 0.05
    if not np.any(fg):
        return None
    has_ring = bool(np.any(bg_ring))

    best_ncc = -1.0
    best_present = False
    min_center_err_bg = math.inf
    center_err_ic = 0.0
    center_contrast = 0.0

    for oy in range(-search, search + 1):
        for ox in range(-search, search + 1):
            sc_p = image[sy + oy - hh:sy + oy - hh + th, sx + ox - hw:sx + ox - hw + tw].astype(np.float32)
            bg_p = mp.image[iv + oy - hh:iv + oy - hh + th, iu + ox - hw:iu + ox - hw + tw].astype(np.float32)
            # Compensate for the translucent white camera view cone over the forward approach path using strictly
            # outer background pixels (`ta < 0.05`) so real icons stay high-contrast while empty in-cone terrain
            # matches `bg_adj`.
            if has_ring:
                cone_tint = np.clip((sc_p[bg_ring] - bg_p[bg_ring]).mean(axis=0), -25.0, 65.0)
                bg_adj = np.clip(bg_p + cone_tint, 0.0, 255.0)
            else:
                bg_adj = bg_p
            exp = trgb * ICON_TINT * a3 + bg_adj * (1.0 - a3)

            sz = sc_p - sc_p.mean()
            ez = exp - exp.mean()
            denom = float(np.sqrt((sz * sz).sum() * (ez * ez).sum()))
            ncc = float((sz * ez).sum() / denom) if denom > 1e-3 else 0.0
            err_bg = float(np.abs(sc_p[fg] - bg_adj[fg]).mean())
            err_ic = float(np.abs(sc_p[fg] - exp[fg]).mean())
            contrast = float(np.abs(exp[fg] - bg_adj[fg]).mean())

            if ncc > best_ncc:
                best_ncc = ncc
            if ncc >= 0.72 and (err_bg - err_ic) >= 35.0 and err_ic <= 52.0:
                best_present = True
            if abs(ox) <= 1 and abs(oy) <= 1 and err_bg < min_center_err_bg:
                min_center_err_bg = err_bg
                center_err_ic = err_ic
                center_contrast = contrast

    if best_present:
        return True

    if (
        kind in RADAR_ALWAYS_ON_KINDS
        and best_ncc < 0.66
        and center_contrast >= 45.0
        and min_center_err_bg <= 36.0
        and (center_err_ic - min_center_err_bg) >= 40.0
    ):
        return False

    return None


@dataclass
class MinimapTargetObservation:
    """Accumulates per-frame minimap icon checks during navigation toward a route stop."""

    target_key: str = ''
    kind: str = ''
    plane: int = 0
    target_pos: Tuple[float, float] = (0.0, 0.0)
    present: int = 0
    absent: int = 0

    def observe(self, image: Optional[np.ndarray], minimap_result) -> Optional[bool]:
        if minimap_result is None or minimap_result.position is None:
            return None
        if getattr(minimap_result, 'similarity', 0.0) < 0.68 or getattr(minimap_result, 'inlier', 0.0) < 0.42:
            return None
        plane = int(getattr(minimap_result, 'plane', 0) or self.plane or 0)
        verdict = minimap_check_target_icon(
            image=image,
            plane=plane,
            player_pos=minimap_result.position,
            target_pos=self.target_pos,
            kind=self.kind,
        )
        if verdict is True:
            self.present += 1
        elif verdict is False:
            self.absent += 1
        return verdict

    @property
    def state(self) -> Optional[bool]:
        """
        Consolidated approach verdict:
        - `True`: unfinished icon seen on the minimap (`present >= 1` and `present >= absent`)
        - `False`: clean map terrain confirmed across `>= 2` frames with zero icon detections (`present == 0`)
        - `None`: insufficient or inconclusive approach frames
        """
        if self.present >= 1 and self.present >= self.absent:
            return True
        if self.absent >= 2 and self.present == 0:
            return False
        return None
