"""
Open-world collectible harvesting (星律 / 乌咪 / 书籍 / 野外宝箱) and exploration milestone tracking.

All collectible placements come from the game data (`assets/map/<plane>/objects.json`, generated from
`worldmap_<scene>` + `world_spawner`):
- `astraxiom` (星律, spawner 8001700, objectType 37): 59 on 新芽山谷 (100000), 46 on 弗利斯城邦 (101000) -> 105 total.
  Uses proximity interaction 10040 (range 1.5 m, auto-collect on approach); each grants 15 map exploration EXP
  (explore.json exploreType 7) and feeds the regional 星律 shrine (explore_oculus: 56 for 100000, 32 for 101000).
- `wumi` (乌咪, spawner 6021230, objectType 163, blueprint 300037): 28 on 100000, 33 on 101000 (+1 in 200000 夏露露村).
  Uses proximity trigger 1006 (range 3.0 m) / blueprint interaction rows (调查 / 抚摸 / 查看 / 与{0}互动); each grants
  15 map exploration EXP (explore.json exploreType 7).
- `readable` (书籍 / 信件 / 泥板书, objectType 13): 12 on 100000, 31 on 101000 (+2 in 200000 夏露露村).
  Uses WorldInteraction 4150 / 10030 (阅读, range 1.5 m); opens the book reader overlay, which is closed back to
  page_main cleanly.
- `chest` (野外宝箱, optional delegation to ChestOpen): 67 on 100000, 9 on 101000 (+8 in 200000).

None of these categories respawn (`reborn == ''`), so `RouteRecord.done()` permanently records collected objects.
When 3D flight is enabled (`nav_fly_plane_allowed(plane)` and `nav_fly_has_stamina is not True`), all open
non-gated collectibles — including clifftops and rooftops — are planned via fast direct 3D aerial routing
(`plan_route(..., walk=False, roads=False)`), while `World.route_start()` automatically checks `nav_has_roof_above`
to route underground/cave collectibles along 3D mesh-layered ground paths. Without flight, safe near-landing
height and ground-walk filtering (`COLLECTIBLE_HEIGHT_LIMIT`, `COLLECTIBLE_WALK`) is applied.
"""
import math
import re
from dataclasses import dataclass
from typing import Dict, Iterable, Optional

import numpy as np
from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import Timer
from alasio.ext.cache import cached_property
from alasio.logger import logger

from assets.base.page.asset import MENU_CLOSE
from module.base.button import ClickButton
from module.base.imread import imread
from module.base.words import has_any_word, has_word, row_word
from module.exception import SCHEDULER_ERRORS
from module.ocr.ocr import Ocr
from module.turns import TurnLimit, turn_delay, turn_stopped
from tasks.chest.chest import CHEST_HEIGHT_LIMIT, CHEST_INTERACTIONS, CHEST_WALK, ChestOpen, node_heights, reachable
from tasks.combat.boss_catch import BossCatchMixin, boss_bar, is_boss_catchable
from tasks.combat.field import FIELD_REFUSED, FieldCombat, FieldWorldGuard
from tasks.combat.team import SIDE_PORTRAITS
from tasks.home.base import known_player_level
from tasks.kibo.catch import KiboCatchUI
from tasks.map.keywords import (
    MapPlane,
    WorldInteraction_2,
    WorldInteraction_3,
    WorldInteraction_6,
    WorldInteraction_30,
    WorldInteraction_36,
    WorldInteraction_39,
    WorldInteraction_70,
    WorldInteraction_72,
    WorldInteraction_114,
    WorldInteraction_120,
    WorldInteraction_122,
    WorldInteraction_123,
    WorldInteraction_4109,
    WorldInteraction_4111,
    WorldInteraction_4113,
    WorldInteraction_4114,
    WorldInteraction_4120,
    WorldInteraction_4122,
    WorldInteraction_4150,
    WorldInteraction_4401,
    WorldInteraction_6000,
    WorldInteraction_8001,
    WorldInteraction_10030,
    WorldInteraction_10031,
)
from tasks.map.keywords.classes import closed_gates
from tasks.map.route.extra import (
    boss_chest_targets,
    boss_targets,
    facility_materials,
    facility_sign_position,
    facility_targets,
    puzzle_spawner_meta,
    reborn_egg_targets,
    scenic_targets,
    story_object_ids,
)
from tasks.map.route.planner import RoutePlan, plan_route, route_points
from tasks.map.route.record import RouteRecord
from tasks.map.route.roads import OFFROAD, load_roads
from tasks.map.route.target import select_targets
from tasks.map.route.walk import load_walk
from tasks.map.world.world import DONE, FAILED, SKIP

# Open-world planes with exploration milestones, walk grids, and minimaps (incl. 夏露露村 200000)
COLLECTIBLE_PLANES = (100000, 101000, 200000)
# Default collectible categories harvested by WorldCollectibles
DEFAULT_CATEGORIES = ('astraxiom', 'wumi', 'readable')
# Core collectible categories tracked by explore_progress_summary()
PROGRESS_CATEGORIES = ('astraxiom', 'wumi', 'readable', 'chest')
# Full open-world exploration categories supported by WorldExplore (including map puzzles, scenic points, wild eggs)
PUZZLE_OBJECT_KINDS = ('kibo_puzzle', 'spirit_puzzle', 'creature_puzzle')
ALL_EXPLORE_CATEGORIES = (
    'astraxiom', 'wumi', 'readable', 'scenic', 'puzzle', 'facility', 'boss', 'kibo_egg', 'chest', 'minigame',
)

# Ground-only safety bounds when 3D flight is unavailable (matches Chest's conservative filter)
COLLECTIBLE_HEIGHT_LIMIT = CHEST_HEIGHT_LIMIT
COLLECTIBLE_WALK = CHEST_WALK

# Arrival thresholds (metres): match the interactRange of each category in world_interact.json
# - astraxiom interact 10040: range 1.5 m (auto-collect on approach; 2.0 m >= STOP_THRESHOLD keeps route_walk
#   on a single flying end=True waypoint instead of splitting into a slow ground approach)
# - readable interact 4150 / 10030: range 1.5 m (阅读)
# - wumi interact 1006: range 3.0 m
# - scenic interact 72: range 1.0 m (景观点 blue light beam — live-calibrated: 1.4 m was outside trigger!)
# - kibo_egg interact 30: range 1.0 m (神秘的蛋？？)
# - puzzle interact 1004: range 7.5 m (golden-halo Kibo auto-solve button lights up within ~4 m)
ASTRAXIOM_THRESHOLD = 2.0
READABLE_THRESHOLD = 1.2
WUMI_THRESHOLD = 1.8
SCENIC_THRESHOLD = 0.8
EGG_THRESHOLD = 0.8
PUZZLE_THRESHOLD = 2.5
FACILITY_THRESHOLD = 4.5
BOSS_THRESHOLD = 14.0

# Book / note / tablet reader overlay close button (live-verified on 1280x720 兽人村民写给朋友的字条):
# dark circular disc with a white 4-point star X; Android KEY_BACK is ignored on this overlay.
# Avoid bottom-center (500..780, 585..635) where 奇波解谜网格 places its 编辑网格 button (Issue #12)
READABLE_CLOSE = ClickButton((1114, 82, 1152, 118), name='READABLE_CLOSE')
OVERLAY_BLANK_TAP = ClickButton((310, 615, 390, 655), name='OVERLAY_BLANK_TAP')
# Scenic Photo Point camera viewfinder (live-calibrated 2026-12-06 on 丰饶谷地 400294, 1280x720):
# Tapping `景观点` opens the scenic camera showing bottom pill `◀ 视角01 ▶` and a large glowing
# cream-yellow shutter disc on the right at (1170, 360); pressing the shutter actually completes `拍照点`.
SCENIC_SHUTTER = ClickButton((1130, 320, 1210, 400), name='SCENIC_SHUTTER')
OCR_SCENIC_VIEW = Ocr((550, 615, 730, 660), name='OCR_SCENIC_VIEW')
# Map Kibo Puzzle live-calibrated controls (verified on 菜鸡喷泉 & 石壶嫩苗):
# Standing within ~4 m lights up the Kibo skill slot at (970, 404) with a bright golden halo and shows the
# bottom-center prompt '打开奇波轮盘,使用更多奇波技能进行解谜'.
KIBO_PUZZLE_BUTTON = ClickButton((942, 376, 998, 432), name='KIBO_PUZZLE_BUTTON')
KIBO_WHEEL_BUTTON = ClickButton((1184, 616, 1236, 668), name='KIBO_WHEEL_BUTTON')
OCR_PUZZLE_HINT = Ocr((380, 505, 960, 585), name='OCR_PUZZLE_HINT')
# 9-slot 奇波解谜网格 (live-calibrated on 1280x720, opened by holding KIBO_PUZZLE_BUTTON ~1.2s):
# Top banner '点击直接释放奇波解谜技能'; 9 diamond slots arranged 1-2-3-2-1; closes via outside tap / BACK.
OCR_PUZZLE_GRID_TITLE = Ocr((500, 88, 780, 130), name='OCR_PUZZLE_GRID_TITLE')
PUZZLE_GRID_CLOSE = ClickButton((1100, 160, 1180, 220), name='PUZZLE_GRID_CLOSE')
PUZZLE_GRID_CENTERS = (
    (640, 224),
    (512, 291), (768, 291),
    (384, 358), (640, 358), (896, 358),
    (512, 425), (768, 425),
    (640, 492),
)
PUZZLE_GRID_SLOTS = tuple(
    ClickButton((cx - 26, cy - 22, cx + 26, cy + 22), name=f'PUZZLE_GRID_SLOT_{idx}')
    for idx, (cx, cy) in enumerate(PUZZLE_GRID_CENTERS, start=1)
)
OCR_EGG_PROMPT = Ocr((720, 150, 1080, 560), name='OCR_EGG_PROMPT')
# World Exploration Facility build/repair card (`建造增效设施`, live-calibrated 2026-12-06 on 1280x720):
# Interact row on page_main shows `建造`; clicking opens the right-side parchment card titled `建造增效设施`,
# material ratios like `4.8万/10` at y=545..582, and the dark pill button `建造` at (835, 625, 1140, 675).
OCR_FACILITY_TITLE = Ocr((800, 44, 960, 86), name='OCR_FACILITY_TITLE')
OCR_FACILITY_COSTS = Ocr((815, 535, 1165, 590), name='OCR_FACILITY_COSTS')
OCR_FACILITY_ACTION = Ocr((820, 615, 1155, 682), name='OCR_FACILITY_ACTION')
FACILITY_BUILD_BUTTON = ClickButton((860, 632, 1115, 668), name='FACILITY_BUILD_BUTTON')
_FACILITY_COST_RE = re.compile(r'([0-9]+(?:\.[0-9]+)?)\s*([万wWkKmM])?\s*[/／]\s*([0-9]+(?:\.[0-9]+)?)\s*([万wWkKmM])?')
# Vertical climb thresholds for 3D leg prioritization (metres)
EXTREME_CLIMB_METRES = 60.0
CLIMB_SPEED_MPS = 3.0

# Matching WorldInteraction rows from world_interact.json / tasks/map/keywords/interaction.py
ASTRAXIOM_INTERACTIONS = [
    WorldInteraction_10031,  # 织补星律 (range 6.0)
    WorldInteraction_2,      # 调查 (range 2.0)
    WorldInteraction_3,      # 调查 (range 2.0)
    WorldInteraction_39,     # 调查 (range 3.0)
]
WUMI_INTERACTIONS = [
    WorldInteraction_2,      # 调查 (range 2.0)
    WorldInteraction_3,      # 调查 (range 2.0)
    WorldInteraction_39,     # 调查 (range 3.0)
    WorldInteraction_70,     # 调查 (range 3.0)
    WorldInteraction_114,    # 抚摸 (range 3.5)
    WorldInteraction_4111,   # 调查 (range 3.0)
    WorldInteraction_4114,   # 查看 (range 2.0)
    WorldInteraction_4401,   # 调查 (range 3.0)
    WorldInteraction_6000,   # 与{0}互动 (range 5.0, matches e.g. 与乌咪互动)
]
READABLE_INTERACTIONS = [
    WorldInteraction_4150,   # 阅读 (range 1.5, primary worldmap interactOption)
    WorldInteraction_10030,  # 阅读 (range 1.5, alternate worldmap interactOption)
    WorldInteraction_4109,   # 阅读 (range 3.0)
    WorldInteraction_2,      # 调查 (fallback)
    WorldInteraction_3,      # 调查 (fallback)
    WorldInteraction_39,     # 调查 (fallback)
    WorldInteraction_4114,   # 查看 (fallback)
]
SCENIC_INTERACTIONS = [
    WorldInteraction_72,     # 景观点 (range 1.0)
    WorldInteraction_6,      # 拍照点 (range 2.0)
    WorldInteraction_36,     # 拍摄 (range 2.0)
    WorldInteraction_2,      # 调查 (fallback)
    WorldInteraction_3,      # 调查 (fallback)
    WorldInteraction_39,     # 调查 (fallback)
]
EGG_INTERACTIONS = [
    WorldInteraction_30,     # 神秘的蛋？？ (range 1.0)
]
PUZZLE_INTERACTIONS = [
    WorldInteraction_2,      # 调查
    WorldInteraction_3,      # 调查
    WorldInteraction_39,     # 调查
    WorldInteraction_122,    # 修复
    WorldInteraction_4113,   # 触摸花瓣
    WorldInteraction_4114,   # 查看
    WorldInteraction_4120,   # 修复
    WorldInteraction_4122,   # 触摸花瓣
]
# `ast_level_pet_puzzle_chest_double_02` (`creature_puzzle`, spawners 999004/999006/999008) Step 1 (`Init_Chest`)
# uses `Node 121: EntityInteract` `'开启'` (`WorldInteraction_123` / `8001`) to fire `Node 122: ResultRewardUpload`.
PUZZLE_REWARD_CHEST_INTERACTIONS = [
    *CHEST_INTERACTIONS,
    WorldInteraction_123,    # 开启 (puzzle_interact_8, range 3.0)
    WorldInteraction_8001,   # 开启 (blueprint mechanism/chest)
    WorldInteraction_120,    # 打开
]

# Exploration EXP per collectible object (tables-3325092/explore.json, exploreType 4 & 7):
# - astraxiom (objectType 37, 星律): 15 exp
# - wumi (objectType 163, 发现乌咪): 15 exp
# - scenic (exploreType 4, 景观点): 10 exp
# - puzzle (objectType 161/162/18, 奇波解谜/息灵解谜): 10 exp
# - readable (书籍) / kibo_egg (野外奇波蛋) / chest (野外宝箱): 0 map explore exp (codex/eggs/loot)
COLLECTIBLE_EXPLORE_EXP = {
    'astraxiom': 15,
    'wumi': 15,
    'scenic': 10,
    'facility': 15,
    'puzzle': 10,
    'kibo_puzzle': 10,
    'spirit_puzzle': 10,
    'creature_puzzle': 10,
    'readable': 0,
    'kibo_egg': 0,
    'chest': 0,
}

# Per-level exploration EXP step costs (tables-3325092/explore_map_reward.json)
# Plane 100000 (mapId 100 新芽山谷): Lv 1=550, Lv 2=550 (cum 1100 -> 新芽山谷飞行解锁), ..., Lv 10 cum 6820
# Plane 101000 (mapId 101 弗利斯城邦): Lv 1=520, Lv 2=520 (cum 1040 -> 弗利斯飞行解锁), ..., Lv 10 cum 6440
EXPLORE_LEVEL_STEPS = {
    100000: (550, 550, 660, 660, 660, 660, 770, 770, 770, 770),
    101000: (520, 520, 620, 620, 620, 620, 730, 730, 730, 730),
}
FLIGHT_UNLOCK_LEVEL = 2
FLIGHT_UNLOCK_EXP = {
    plane: sum(steps[:FLIGHT_UNLOCK_LEVEL])
    for plane, steps in EXPLORE_LEVEL_STEPS.items()
}

# 星律 shrine submission costs per level (tables-3325092/explore_oculus.json):
# - Plane 100000 (region 100): 10 levels, 56 total 星律 needed (59 exist on plane)
# - Plane 101000 (region 101): 7 levels, 32 total 星律 needed (46 exist on plane)
OCULUS_LEVEL_COSTS = {
    100000: (3, 3, 4, 5, 5, 6, 7, 7, 8, 8),
    101000: (3, 4, 4, 5, 5, 5, 6),
}

# Bigmap right-side 探索度 button (verified on collection/map/bigmap/open.webp & fris_zoom15.webp)
BIGMAP_EXPLORE_BUTTON = ClickButton((1196, 466, 1248, 518), name='BIGMAP_EXPLORE')
OCR_BIGMAP_EXPLORE = Ocr((1175, 500, 1278, 535), name='OCR_BIGMAP_EXPLORE')
# 探索度lv9 on both clients, read as 探索度Iv9 at times
_EXPLORE_LV_RE = re.compile(r'(?:[li|]v\.?|等级|レベル)\s*(\d+)', re.IGNORECASE)


def normalize_categories(categories: Iterable[str]) -> tuple:
    """
    Validate and deduplicate collectible categories while preserving caller order.
    """
    out = []
    for cat in categories:
        if cat not in ALL_EXPLORE_CATEGORIES:
            raise ValueError(
                f'Unknown collectible category: {cat!r} (expected one of {ALL_EXPLORE_CATEGORIES})'
            )
        if cat not in out:
            out.append(cat)
    return tuple(out)


def is_puzzle_hint(text: str) -> bool:
    """
    If the text over the action bar is the hint of a kibo puzzle, 打开奇波轮盘...解谜 (JP キボ / 謎解き).
    """
    return has_any_word(text, '奇波', 'キボ', '解谜', '謎解き')


def parse_explore_level(text: str) -> Optional[int]:
    """
    Parse the bigmap 探索度 badge text (e.g. '探索度lv2', '探索度 lv 1') into its integer level.
    """
    match = _EXPLORE_LV_RE.search(str(text or ''))
    return int(match.group(1)) if match else None


def estimate_explore_level(plane, exp: int) -> int:
    """
    Estimated regional exploration level reached by `exp` cumulative exploration points.
    """
    pid = MapPlane.find(plane).id
    steps = EXPLORE_LEVEL_STEPS.get(pid, ())
    level = 0
    total = 0
    for step in steps:
        total += step
        if exp < total:
            break
        level += 1
    return level


def estimate_oculus_level(plane, astraxiom_collected: int) -> int:
    """
    Number of 星律 shrine levels (explore_oculus.json) unlockable with `astraxiom_collected`.
    """
    pid = MapPlane.find(plane).id
    costs = OCULUS_LEVEL_COSTS.get(pid, ())
    level = 0
    needed = 0
    for cost in costs:
        needed += cost
        if astraxiom_collected < needed:
            break
        level += 1
    return level


def collectible_walk(target, teleports, walk, roads, limit=COLLECTIBLE_WALK) -> float:
    """
    Shortest ground walk cost from any usable teleport landing to `target`, in road metres
    (off-road metres weighted by `OFFROAD`). Returns `inf` if unreachable or farther than `OFFROAD * limit`.
    """
    best = math.inf
    max_cost = OFFROAD * limit
    ordered = sorted(
        ((math.dist(tp.landing, target.position), tp) for tp in teleports),
        key=lambda item: item[0],
    )
    for dist, teleport in ordered:
        if dist > max_cost or dist >= best:
            break
        route = route_points(walk, roads, teleport.landing, target.position)
        if not route.points:
            continue
        best = min(best, route.road + OFFROAD * route.offroad)
    return best


def is_book_reader_close_button(image) -> bool:
    """
    Detect the dark circular close button with a white 4-point star X at `READABLE_CLOSE` (1114, 82, 1152, 118)
    used by open-world book / note / tablet reader overlays (`阅读`).
    Live-verified: inner white cross has ~81 bright white pixels surrounded by a dark circular rim.
    """
    if image is None or getattr(image, 'ndim', 0) < 3:
        return False
    x1, y1, x2, y2 = READABLE_CLOSE.area
    if image.shape[0] < y2 or image.shape[1] < x2:
        return False
    patch = image[y1:y2, x1:x2]
    inner = patch[7:29, 8:30]
    white_inner = int(((inner[:, :, 0] > 205) & (inner[:, :, 1] > 205) & (inner[:, :, 2] > 205)).sum())
    if not (35 <= white_inner <= 220):
        return False
    # Outer ring around the inner cross must be dark (prevents matching white popups or bright sky)
    outer_mask = np.ones(patch.shape[:2], dtype=bool)
    outer_mask[7:29, 8:30] = False
    outer = patch[outer_mask]
    if float(outer.mean()) > 125.0:
        return False
    white_outer = int(((outer[:, 0] > 205) & (outer[:, 1] > 205) & (outer[:, 2] > 205)).sum())
    return white_outer < 120


def parse_facility_cost_ratios(lines) -> list[tuple[int, int]]:
    """
    Parse material ratio pills from the `建造增效设施` card (e.g. `['4.8万/10', '1.5万/10']`
    -> `[(48000, 10), (15000, 10)]`). Returns `(have, need)` integer pairs.
    """
    mult = {'万': 10_000, 'w': 10_000, 'W': 10_000, 'k': 1_000, 'K': 1_000, 'm': 1_000_000, 'M': 1_000_000}
    out = []
    for raw in lines:
        for m in _FACILITY_COST_RE.finditer(str(raw or '').replace(' ', '')):
            h_val = float(m.group(1)) * mult.get(m.group(2) or '', 1)
            n_val = float(m.group(3)) * mult.get(m.group(4) or '', 1)
            if n_val > 0:
                out.append((int(round(h_val)), int(round(n_val))))
    return out


def is_scenic_camera_shutter(image) -> bool:
    """
    Detect the large glowing cream-yellow shutter disc at `SCENIC_SHUTTER` (1170, 360) in the
    scenic viewpoint camera UI (`景观点` -> `视角01`).
    Live-calibrated 2026-12-06: inner 40x40 patch has warm bright uniform fill
    (R >= 225, G >= 205, B >= 145, R - B >= 25, std <= 22).
    """
    if image is None or getattr(image, 'ndim', 0) < 3:
        return False
    if image.shape[0] < 400 or image.shape[1] < 1210:
        return False
    inner = image[340:380, 1150:1190]
    r, g, b = float(inner[:, :, 0].mean()), float(inner[:, :, 1].mean()), float(inner[:, :, 2].mean())
    max_ch_std = float(inner.std(axis=(0, 1)).max())
    return r >= 220.0 and g >= 200.0 and b >= 140.0 and (r - b) >= 25.0 and max_ch_std <= 25.0


def is_puzzle_button_ready(image, threshold: int = 160, quadrant_min: int = 20) -> bool:
    """
    Detect the bright golden-yellow circular halo glowing around `KIBO_PUZZLE_BUTTON` center `(970, 404)`
    when standing next to an unsolved `kibo_puzzle` / `spirit_puzzle` / `creature_puzzle`.
    Requires golden pixels in all four quadrants of the ring so bright terrain cannot false-trigger.
    Live-calibrated on 菜鸡喷泉 & 石壶嫩苗.
    """
    if image is None or getattr(image, 'ndim', 0) < 3:
        return False
    if image.shape[0] < 460 or image.shape[1] < 1030:
        return False
    import cv2
    crop = image[352:456, 918:1022]
    hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)
    yy, xx = np.ogrid[:crop.shape[0], :crop.shape[1]]
    dy = yy - 52
    dx = xx - 52
    dist2 = dx * dx + dy * dy
    ring = (dist2 >= 30 ** 2) & (dist2 <= 48 ** 2)
    gold = ring & (hsv[:, :, 0] >= 15) & (hsv[:, :, 0] <= 42) & (hsv[:, :, 1] >= 45) & (hsv[:, :, 2] >= 200)
    if int(gold.sum()) < threshold:
        return False
    q1 = int((gold & (dx >= 0) & (dy < 0)).sum())
    q2 = int((gold & (dx < 0) & (dy < 0)).sum())
    q3 = int((gold & (dx < 0) & (dy >= 0)).sum())
    q4 = int((gold & (dx >= 0) & (dy >= 0)).sum())
    return min(q1, q2, q3, q4) >= quadrant_min


# 9-slot 奇波解谜网格 canonical element order populated by in-game 「一键装配」 (live-verified 2026-12-06):
# Slot 1..9 cover all 9 puzzle elements independently of the 3-character combat squad.
PUZZLE_GRID_DEFAULT_ELEMENTS = ('火', '风', '地', '木', '冰', '水', '雷', '光', '暗')
PUZZLE_GRID_EDIT_BUTTON = ClickButton((500, 585, 780, 635), name='PUZZLE_GRID_EDIT')
PUZZLE_GRID_AUTO_EQUIP_BUTTON = ClickButton((860, 600, 1100, 642), name='PUZZLE_GRID_AUTO_EQUIP')
PUZZLE_GRID_EDITOR_CLOSE = ClickButton((1224, 6, 1264, 46), name='PUZZLE_GRID_EDITOR_CLOSE')
OCR_PUZZLE_GRID_EDITOR = Ocr((690, 95, 960, 135), name='OCR_PUZZLE_GRID_EDITOR')
OCR_PUZZLE_GRID_TUTORIAL = Ocr((500, 595, 760, 645), name='OCR_PUZZLE_GRID_TUTORIAL')


def parse_puzzle_grid_order(raw: str) -> tuple:
    """
    Parse comma/whitespace-separated element order for puzzle grid slots 1..9.
    Falls back to `PUZZLE_GRID_DEFAULT_ELEMENTS` if empty or invalid.
    """
    if not raw:
        return PUZZLE_GRID_DEFAULT_ELEMENTS
    tokens = [tok.strip() for tok in str(raw).replace('，', ',').replace(' ', ',').split(',') if tok.strip()]
    if not tokens:
        return PUZZLE_GRID_DEFAULT_ELEMENTS
    return tuple(tokens[:len(PUZZLE_GRID_SLOTS)])


def puzzle_grid_slot_for_element(
    element: str,
    order: Iterable[str] = PUZZLE_GRID_DEFAULT_ELEMENTS,
) -> Optional[ClickButton]:
    """
    Return the `PUZZLE_GRID_SLOTS` button assigned to `element` under `order`, or None if unmapped.
    """
    elem = (element or '').strip()
    if not elem:
        return None
    for idx, item in enumerate(order):
        if idx >= len(PUZZLE_GRID_SLOTS):
            break
        if item.strip() == elem:
            return PUZZLE_GRID_SLOTS[idx]
    return None


def puzzle_grid_populated_slots(
    image,
    std_min: float = 20.0,
    val_min: float = 74.0,
    sat_p90_min: float = 18.0,
) -> list:
    """
    Detect which of the 9 diamond slots (`1..9`) on the `奇波解谜网格` overlay contain a Kibo portrait.
    Live-calibrated on 1280x720 (`2026-12-06` & `12-07` bright sky): empty slots are flat grey/translucent
    white (`rgb_std <= 12` or `sat_p90 <= 14`), whereas populated Kibo icons + element badges exhibit strong
    edge contrast (`rgb_std >= 20`, `val >= 74`) and either color saturation (`sat_p90 >= 18`) or crisp
    monochrome portrait contrast (`rgb_std >= 28`, covering white/pale-gold `光` / `冰` Kibos over bright sky).
    """
    if image is None or getattr(image, 'ndim', 0) < 3:
        return []
    if image.shape[0] < 520 or image.shape[1] < 930:
        return []
    import cv2
    out = []
    for btn in PUZZLE_GRID_SLOTS:
        x1, y1, x2, y2 = btn.area
        patch = image[y1:y2, x1:x2]
        p_std = float(patch.std())
        if p_std < std_min:
            continue
        hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
        if float(hsv[:, :, 2].mean()) < val_min:
            continue
        if float(np.percentile(hsv[:, :, 1], 90)) >= sat_p90_min or p_std >= 28.0:
            out.append(btn)
    return out


PETELEM_TEMPLATE_SLUGS = (
    ('火', 'fire'),
    ('风', 'wind'),
    ('地', 'earth'),
    ('木', 'wood'),
    ('冰', 'ice'),
    ('水', 'water'),
    ('雷', 'thunder'),
    ('光', 'light'),
    ('暗', 'dark'),
)
_PETELEM_TEMPLATES_CACHE = None


def _load_petelem_templates():
    """
    Load the 9 unpacked `29x29` RGBA `UI/Icon/PetElem/tex_icon_petelem_*.png` templates
    (`assets/map/petelem/*.webp`, converted BGRA -> RGB + `alpha > 140` mask to match `device.image`).
    """
    global _PETELEM_TEMPLATES_CACHE
    if _PETELEM_TEMPLATES_CACHE is not None:
        return _PETELEM_TEMPLATES_CACHE
    import os
    import cv2

    tpl_dir = os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'assets', 'map', 'petelem')
    )
    loaded = []
    for cn, slug in PETELEM_TEMPLATE_SLUGS:
        path = os.path.join(tpl_dir, f'{slug}.webp')
        if not os.path.isfile(path):
            continue
        bgra = imread(path, cv2.IMREAD_UNCHANGED)
        if bgra is None or bgra.ndim != 3 or bgra.shape[2] < 4:
            continue
        rgba = cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGBA)
        mask = (rgba[:, :, 3] > 140).astype(np.uint8)
        denom = max(1, int(mask.sum()) * 3)
        loaded.append((cn, rgba[:, :, :3], mask, denom))
    _PETELEM_TEMPLATES_CACHE = tuple(loaded)
    return _PETELEM_TEMPLATES_CACHE


def puzzle_grid_detect_slot_elements(
    image,
    populated: Optional[Iterable[ClickButton]] = None,
    rmse_max: float = 26.0,
) -> Dict[ClickButton, list]:
    """
    Identify the exact element badge(s) (`火/风/地/木/冰/水/雷/光/暗`) rendered inside each populated
    `奇波解谜网格` slot on a 1280x720 RGB screenshot (`< 0.5 ms` across all 9 slots).

    `pagePetDecryptEditRoulette.lua:getAutoSetData` fills `一键装配` via `table.insert(result, v.guid)`
    across 4 passes (non-busy primary -> non-busy secondary -> HomeLabour-busy primary -> HomeLabour-busy
    secondary), shifting slot indices whenever any element's Kibo is stationed at Home. Matching the
    `cellDecryptPetElementIcon` (`29x29` in 1280x720, centered near `(cx + 1, cy + 6)`) directly on the
    live screenshot makes element targeting 100% immune to `一键装配` slot shifts.
    """
    if image is None or getattr(image, 'ndim', 0) < 3:
        return {}
    h, w = image.shape[:2]
    if h < 520 or w < 930:
        return {}
    templates = _load_petelem_templates()
    if not templates:
        return {}
    import cv2

    pop_list = list(populated) if populated is not None else puzzle_grid_populated_slots(image)
    if not pop_list:
        return {}
    pop_set = set(pop_list)
    detected: Dict[ClickButton, list] = {}
    for (cx, cy), btn in zip(PUZZLE_GRID_CENTERS, PUZZLE_GRID_SLOTS):
        if btn not in pop_set:
            continue
        x1, y1 = max(0, cx - 42), max(0, cy - 20)
        x2, y2 = min(w, cx + 42), min(h, cy + 32)
        roi = image[y1:y2, x1:x2]
        if roi.shape[0] < 29 or roi.shape[1] < 29:
            continue
        hits = []
        for cn, tpl_rgb, tpl_mask, denom in templates:
            res = cv2.matchTemplate(roi, tpl_rgb, cv2.TM_SQDIFF, mask=tpl_mask)
            min_val, _, min_loc, _ = cv2.minMaxLoc(res)
            if not math.isfinite(float(min_val)):
                continue
            rmse = math.sqrt(max(0.0, float(min_val)) / denom)
            if rmse <= rmse_max:
                hits.append((rmse, cn, min_loc))
        if not hits:
            continue
        hits.sort(key=lambda item: item[0])
        accepted_locs = []
        elems = []
        for _rmse, cn, loc in hits:
            if any(math.hypot(loc[0] - px, loc[1] - py) < 14.0 for px, py in accepted_locs):
                continue
            accepted_locs.append(loc)
            if cn not in elems:
                elems.append(cn)
            if len(elems) >= 2:
                break
        if elems:
            detected[btn] = elems
    return detected


def collectible_leg_value(leg, record=None) -> float:
    """
    Estimated exploration yield per minute of a leg: prioritizes legs dense with exploration-EXP
    collectibles (星律 / 乌咪 = 15 EXP each) while penalizing heavy vertical climbs so normal
    flat/hilltop legs harvest before extreme sky-tower spires (e.g. 日渡塔 +183 m).
    """
    start_h = getattr(getattr(leg, 'teleport', None), 'landing_height', 0.) or 0.
    climb_m = 0.
    max_step_climb = 0.
    prev_h = float(start_h)
    score = 0.
    for target in leg.targets:
        weight = record.weight(target) if record is not None else 1.
        base = COLLECTIBLE_EXPLORE_EXP.get(target.kind, 0) or 5
        score += base * weight
        th = float(getattr(target, 'height', 0.) or 0.)
        if prev_h and th:
            dh = max(0., th - prev_h)
            climb_m += dh
            if dh > max_step_climb:
                max_step_climb = dh
        if th:
            prev_h = th
    minutes = (leg.length / 6. + climb_m / CLIMB_SPEED_MPS + len(leg.targets) * 5. + 10.) / 60.
    if max_step_climb > EXTREME_CLIMB_METRES:
        score *= 0.15
    return score / max(minutes, 1e-6)


@dataclass(frozen=True)
class CategoryProgress:
    """Collected and remaining counts for one collectible category on a plane."""
    category: str
    total: int
    collected: int
    remaining: int
    open_remaining: int
    gated_remaining: int
    unreachable: int
    exp_per_item: int
    collected_exp: int
    remaining_exp: int
    open_remaining_exp: int


@dataclass(frozen=True)
class ExploreProgress:
    """Regional collectible completion and exploration milestone progress on one plane."""
    plane: int
    plane_cn: str
    categories: Dict[str, CategoryProgress]
    collected_exp: int
    remaining_exp: int
    open_remaining_exp: int
    total_collectible_exp: int
    base_exp: int
    estimated_exp: int
    flight_unlock_exp: int
    flight_unlock_ratio: float
    flight_unlocked_estimate: bool
    estimated_level: int
    oculus_collected: int
    oculus_required: int
    oculus_level: int

    def __str__(self):
        parts = [f'{cat}={p.collected}/{p.total}(open_left={p.open_remaining})'
                 for cat, p in self.categories.items()]
        flight = f'{self.estimated_exp}/{self.flight_unlock_exp} ({self.flight_unlock_ratio:.0%})' \
            if self.flight_unlock_exp else 'n/a'
        return (f'ExploreProgress({self.plane_cn}: {", ".join(parts)}, '
                f'exp={self.estimated_exp}, flight={flight}, lv~{self.estimated_level}, '
                f'oculus={self.oculus_collected}/{self.oculus_required} lv{self.oculus_level})')


def _is_collected(record, target) -> bool:
    if record is None:
        return False
    entry = record.entries.get(target.key)
    if not entry:
        return False
    return entry.get('status') == 'done' or bool(entry.get('taken'))


def _is_unreachable(record, target) -> bool:
    if record is None:
        return False
    entry = record.entries.get(target.key)
    return bool(entry) and entry.get('status') == 'unreachable' and not record.available(target)


def explore_progress_summary(plane, record, gates=None, base_exp: int = 0) -> ExploreProgress:
    """
    Compute collected & remaining counts per collectible category (`astraxiom`, `wumi`, `readable`, `chest`),
    estimated exploration points, regional flight-unlock progress, and 星律 shrine level for `plane`.

    Args:
        plane (MapPlane | int | str): Target plane (e.g. 100000 or 101000)
        record (RouteRecord | None): Account route record
        gates (Iterable[WorldGate] | None): Closed gates of the plane; when None, uses default closed gates
            with unknown story conditions (`closed_gates(plane, lambda _: None)`)
        base_exp (int): Optional extra exploration EXP already earned from other sources (e.g. teleports)

    Returns:
        ExploreProgress:
    """
    plane_obj = MapPlane.find(plane)
    pid = plane_obj.id
    closed = list(closed_gates(pid, lambda _: None) if gates is None else gates)

    categories: Dict[str, CategoryProgress] = {}
    collected_exp = 0
    remaining_exp = 0
    open_remaining_exp = 0

    for cat in PROGRESS_CATEGORIES:
        targets = select_targets(pid, categories=[cat])
        total = len(targets)
        collected = 0
        open_remaining = 0
        gated_remaining = 0
        unreachable = 0
        for target in targets:
            if _is_collected(record, target):
                collected += 1
                continue
            if _is_unreachable(record, target):
                unreachable += 1
            if any(g.covers(*target.position) for g in closed):
                gated_remaining += 1
            else:
                open_remaining += 1
        remaining = total - collected
        exp_each = COLLECTIBLE_EXPLORE_EXP.get(cat, 0)
        cat_collected_exp = collected * exp_each
        cat_remaining_exp = remaining * exp_each
        cat_open_remaining_exp = open_remaining * exp_each
        collected_exp += cat_collected_exp
        remaining_exp += cat_remaining_exp
        open_remaining_exp += cat_open_remaining_exp
        categories[cat] = CategoryProgress(
            category=cat,
            total=total,
            collected=collected,
            remaining=remaining,
            open_remaining=open_remaining,
            gated_remaining=gated_remaining,
            unreachable=unreachable,
            exp_per_item=exp_each,
            collected_exp=cat_collected_exp,
            remaining_exp=cat_remaining_exp,
            open_remaining_exp=cat_open_remaining_exp,
        )

    estimated_exp = max(int(base_exp), 0) + collected_exp
    flight_exp = FLIGHT_UNLOCK_EXP.get(pid, 0)
    flight_ratio = min(estimated_exp / flight_exp, 1.0) if flight_exp > 0 else 1.0
    flight_unlocked = estimated_exp >= flight_exp if flight_exp > 0 else True
    oculus_collected = categories['astraxiom'].collected
    oculus_required = sum(OCULUS_LEVEL_COSTS.get(pid, ()))

    return ExploreProgress(
        plane=pid,
        plane_cn=plane_obj.cn,
        categories=categories,
        collected_exp=collected_exp,
        remaining_exp=remaining_exp,
        open_remaining_exp=open_remaining_exp,
        total_collectible_exp=collected_exp + remaining_exp,
        base_exp=max(int(base_exp), 0),
        estimated_exp=estimated_exp,
        flight_unlock_exp=flight_exp,
        flight_unlock_ratio=flight_ratio,
        flight_unlocked_estimate=flight_unlocked,
        estimated_level=estimate_explore_level(pid, estimated_exp),
        oculus_collected=oculus_collected,
        oculus_required=oculus_required,
        oculus_level=estimate_oculus_level(pid, oculus_collected),
    )


class WorldCollectibles(BossCatchMixin, FieldWorldGuard, FieldCombat, ChestOpen, KiboCatchUI):
    """
    Open-world collectible harvester for 星律 (`astraxiom`), 乌咪 (`wumi`), 书籍 (`readable`),
    and optional `chest` delegation across open-world planes `(100000, 101000)`.
    """
    # Opportunistically open random field chests encountered while on foot
    WORLD_CHESTS = True
    # Skip one stubborn cave/tower leg after 3 failures instead of aborting the remaining legs on the plane
    LEG_FAILURES_SKIP = 3
    FAILURES_IN_ROW = 12
    # Ground-only mode skips legs whose teleport is locked rather than walking across cliffs;
    # aerial mode overrides route_fallback() to allow direct 3D flight legs within FLY_MAX_DIST
    FALLBACK_METRES = 0.
    # None outside collect_plane(); bool while a pass is active so route_fallback() matches the active pass
    _collect_aerial_pass: Optional[bool] = None
    _active_route_record: Optional[RouteRecord] = None

    def is_world_combat(self):
        # Never dismount mid-route to fight random road mobs; target stops call field_fight() explicitly upon arrival.
        return False

    def handle_walk_combat(self):
        from tasks.map.control.state import NavState

        return NavState.handle_walk_combat(self)

    # Stop handler timing parameters
    ASTRAXIOM_WAIT = 1.5
    ASTRAXIOM_SETTLE = 1.0
    WUMI_ROW_WAIT = 3.0
    SCENIC_ROW_WAIT = 5.6
    FACILITY_ROW_WAIT = 4.5
    WUMI_RETAP = 2.5
    WUMI_TAPS = 3
    WUMI_SETTLE = 1.5
    # `ast_level_puzzle_umi.asset` (blueprint 300037) FlowCanvas graph executes `Wait(time=4.5s)` after
    # `调查` (`EntityInteract` -> `PlayablePageInteract(hide)`) before firing `ResultRewardUpload` and
    # `SetPuzzleState(Custom State=4)`. Opening `page_bigmap` / teleporting before 4.5s aborts server upload.
    WUMI_POST_TAP_SETTLE = 5.2
    READABLE_ROW_WAIT = 3.0
    READABLE_RETAP = 2.0
    READABLE_TAPS = 3
    READABLE_SETTLE = 1.0
    COLLECT_TAPS = 3
    COLLECT_RETAP = 2.5
    OVERLAY_CLOSE_TIMEOUT = 8.0
    BOOK_CLOSE_TIMEOUT = 10.0
    OVERLAY_BACK_INTERVAL = 2.0

    @cached_property
    def collected_counts(self) -> Dict[str, int]:
        """Per-category collectible counts completed in this run."""
        return {cat: 0 for cat in ALL_EXPLORE_CATEGORIES}

    def route_threshold(self, stop):
        """
        Category-specific arrival radius matching exact world_interact ranges:
        - astraxiom: 2.0 m (single flying end=True waypoint)
        - readable: 1.2 m (range 1.5 m)
        - wumi: 1.8 m (range 3.0 m)
        - scenic / kibo_egg: 0.8 m (range 1.0 m; live-calibrated: 1.4 m misses scenic beam)
        - kibo_puzzle / spirit_puzzle / creature_puzzle: 2.5 m (golden halo triggers within ~4 m)
        """
        kind = stop.target.kind if stop.target is not None else stop.kind
        if kind == 'astraxiom':
            return ASTRAXIOM_THRESHOLD
        if kind == 'readable':
            return READABLE_THRESHOLD
        if kind == 'wumi':
            return WUMI_THRESHOLD
        if kind == 'scenic':
            return SCENIC_THRESHOLD
        if kind == 'kibo_egg':
            return EGG_THRESHOLD
        if kind in PUZZLE_OBJECT_KINDS or kind == 'puzzle':
            return PUZZLE_THRESHOLD
        if kind == 'facility':
            return FACILITY_THRESHOLD
        if kind == 'boss':
            return BOSS_THRESHOLD
        return super().route_threshold(stop)

    def collectible_flight_enabled(self, plane) -> bool:
        """
        Whether 3D aerial harvesting is enabled on `plane`: regional flight must be allowed
        (`nav_fly_plane_allowed(plane)`) and the mount must not be a stamina-bound glider
        (`nav_fly_has_stamina is not True`). Respects an explicit ground-only pass (`_collect_aerial_pass is False`).
        """
        if self._collect_aerial_pass is False:
            return False
        pid = MapPlane.find(plane).id
        if not self.nav_fly_plane_allowed(plane=pid):
            return False
        if self.nav_fly_has_stamina is True:
            return False
        return True

    def collectible_targets(
        self,
        plane,
        record,
        categories=DEFAULT_CATEGORIES,
        allow_flight=None,
        region_mode=None,
        regions=None,
    ):
        """
        Select uncollected targets of `categories` on `plane`.
        - Excludes `isstory == 1` quest-only instances so targets match official `探索度` totals 1-for-1.
        - Filters by user-configured `RegionMode` / `Regions` sub-region scope when specified.
        - Filters already-collected or temporarily cooling-down targets via `RouteRecord`.
        - Strictly excludes targets covered by closed `WorldGate` polygons (`nav_gates_closed(plane)`).
        - When 3D flight is enabled (`allow_flight`), unlocks all open non-gated collectibles including
          high-altitude / clifftop placements (`World.route_start()` still automatically routes under-roof
          collectibles on 3D mesh layers via `nav_has_roof_above`).
        - Without flight, keeps the conservative near-landing height & ground-walk filter (`COLLECTIBLE_HEIGHT_LIMIT`,
          `COLLECTIBLE_WALK`), matching `Chest`.

        Returns:
            list[RouteTarget]:
        """
        from tasks.explore.region_plan import filter_targets_by_regions

        cats = normalize_categories(categories)
        if not cats:
            return []
        plane_obj = MapPlane.find(plane)
        pid = plane_obj.id
        if allow_flight is None:
            allow_flight = self.collectible_flight_enabled(pid)

        gates = self.nav_gates_closed(pid)
        story_ids = story_object_ids(pid)
        selected = []
        obj_cats = []
        for cat in cats:
            if cat == 'puzzle':
                obj_cats.extend(PUZZLE_OBJECT_KINDS)
            elif cat == 'scenic':
                selected.extend(scenic_targets(pid))
            elif cat == 'facility':
                selected.extend(facility_targets(pid))
            elif cat == 'boss':
                selected.extend(boss_targets(pid))
            elif cat == 'kibo_egg':
                obj_cats.append('kibo_egg')
                selected.extend(reborn_egg_targets(pid))
            elif cat == 'minigame':
                if pid in (100000, 101000):
                    from tasks.explore.minigames.data import minigame_specs

                    panel_only = self._challenges_only()
                    selected.extend(s.to_route_target() for s in minigame_specs(pid)
                                    if not s.is_story and (not panel_only or s.counts_for_exploration))
            else:
                obj_cats.append(cat)
        if obj_cats:
            non_story = [t for t in select_targets(pid, categories=obj_cats) if t.object_id not in story_ids]
            selected = non_story + selected
        if regions is not None or region_mode is not None:
            selected = filter_targets_by_regions(
                pid, selected, region_mode=region_mode or 'auto', configured_regions=regions
            )
        if record is not None:
            selected = record.filter(selected)
        has_cond = 'nav_condition' in getattr(self, '__dict__', {}) or hasattr(
            getattr(self, 'config', None), 'config_name'
        )
        cond_fn = getattr(self, 'nav_condition', None) if has_cond else None
        candidates = [
            t for t in selected
            if not any(g.covers(*t.position) for g in gates)
            and (not t.appear or cond_fn is None or cond_fn(t.appear) is not False)
        ]

        if allow_flight:
            targets = candidates
        else:
            teleports = self.world_teleports(pid)
            heights = node_heights(pid)
            walk = load_walk(pid)
            roads = load_roads(pid) if walk is not None else None
            # Small safe village planes (200000 夏露露村, no flight) allow whole-village ground reachability
            walk_limit = 400.0 if pid == 200000 else COLLECTIBLE_WALK
            max_cost = OFFROAD * walk_limit
            targets = [
                t for t in candidates
                if reachable(t, teleports, heights, limit=COLLECTIBLE_HEIGHT_LIMIT)
                and collectible_walk(t, teleports, walk, roads, limit=walk_limit) <= max_cost
            ]

        mode = '3d-flight' if allow_flight else 'ground'
        logger.attr('CollectibleTargets', f'{plane_obj.cn} ({mode}, {",".join(cats)}): {len(targets)}')
        return targets

    def route_fallback(self, teleport, position):
        """
        When a leg's teleport turns out locked:
        - With 3D flight active on the plane, fall back to the nearest unlocked landing within `FLY_MAX_DIST`
          whose aerial chord is clear of closed `WorldGate` polygons.
        - Without flight, delegate to `World.route_fallback` (`FALLBACK_METRES = 0.` skips the locked leg).
        """
        plane = teleport.arrival_plane
        if not self.collectible_flight_enabled(plane):
            return super().route_fallback(teleport, position)
        from tasks.map.bigmap.bigmap import nearest_teleport
        tried = set()
        blocked_by_gate = False
        while 1:
            candidate = nearest_teleport(plane, position, exclude=self.teleport_locked | tried)
            if candidate is None:
                if blocked_by_gate:
                    logger.info(f'Leg of {teleport.cn} skipped: every nearby landing crosses a closed gate')
                    return False
                logger.warning(f'No activated teleport on {MapPlane.find(plane).cn}')
                return None
            dist = math.dist(candidate.landing, position)
            max_dist = self._fly_max_dist() if hasattr(self, '_fly_max_dist') else self.FLY_MAX_DIST
            if dist > max_dist:
                logger.info(f'Leg of {teleport.cn} skipped: nearest landing {candidate.cn} is {dist:.0f} m away')
                return False
            if not self.nav_flight_clear_of_gates(plane.id, candidate.landing, position):
                logger.info(f'Leg of {teleport.cn} skipped: aerial path from {candidate.cn} crosses a closed gate')
                blocked_by_gate = True
                tried.add(candidate)
                continue
            if self.teleport(candidate):
                return candidate
            tried.add(candidate)

    def close_overlay_to_main(self, timeout=None, settle=1.0, prefer_readable_close=False) -> bool:
        """
        Dismiss any modal overlay (book reader, discovery/reward popup, guide card, or brief dialog)
        until the world HUD (`is_in_main()`) stays settled.

        Returns:
            bool: True if returned cleanly to `page_main`, False on timeout
        """
        deadline = Timer(self.OVERLAY_CLOSE_TIMEOUT if timeout is None else timeout, count=4).start()
        settle_timer = Timer(settle, count=2)
        back_timer = Timer(self.OVERLAY_BACK_INTERVAL).start()
        fallback_tries = 0
        for _ in self.loop():
            if self.is_in_main():
                settle_timer.start()
                if settle_timer.reached():
                    return True
                continue
            settle_timer.clear()
            if deadline.reached():
                logger.warning('WorldCollectibles: overlay did not close back to page_main in time')
                return False
            if self.ui_additional():
                back_timer.reset()
                continue
            if self.handle_popup_cancel():
                back_timer.reset()
                continue
            if self._puzzle_grid_is_open(self.device.image):
                if self.click_interval(PUZZLE_GRID_CLOSE, interval=1.2):
                    logger.info('WorldCollectibles: closing 奇波解谜网格 via PUZZLE_GRID_CLOSE')
                    back_timer.reset()
                    continue
            if is_book_reader_close_button(self.device.image):
                if self.click_interval(READABLE_CLOSE, interval=1.5):
                    logger.info('WorldCollectibles: closing book reader overlay via READABLE_CLOSE')
                    back_timer.reset()
                    continue
            if self.appear_then_click(MENU_CLOSE, interval=1.5):
                back_timer.reset()
                continue
            if self.handle_ui_back(interval=1.5):
                back_timer.reset()
                continue
            if back_timer.reached():
                if prefer_readable_close and fallback_tries % 3 == 0:
                    logger.info('WorldCollectibles: closing readable overlay via READABLE_CLOSE fallback')
                    self.device.click(READABLE_CLOSE)
                elif fallback_tries % 3 == 1:
                    logger.info('WorldCollectibles: closing overlay with BACK/ESC')
                    self.device.key_back()
                else:
                    logger.info('WorldCollectibles: closing overlay via blank tap fallback')
                    self.device.click(OVERLAY_BLANK_TAP)
                fallback_tries += 1
                back_timer.reset()
        return False

    def _has_nav_context(self) -> bool:
        return 'nav_walk' in getattr(self, '__dict__', {}) or hasattr(getattr(self, 'config', None), 'config_name')

    def _target_above_ground(self, stop) -> float:
        """
        Metres that `stop.target` floats/sits above the open-air ground NavMesh directly underneath it.
        Returns 0.0 when on the ground, under a low ceiling (<8.5m headroom), or when mesh/height data is unavailable.
        High sky-bridges >= 8.5m overhead (e.g. `迹影崖谷 3600772` at y=177.3m floating +11.9m above y=165.4m under a
        y=198.6m sky-arch) preserve `stop_h - max(below)` so `collect_astraxiom` hover-sweeps up to `stop_h`.
        """
        target = getattr(stop, 'target', None)
        if target is None or not getattr(target, 'height', None):
            return 0.0
        plane = getattr(target, 'plane', None) or getattr(getattr(self, 'minimap', None), 'plane', None)
        if not plane or not hasattr(self, 'nav_walk') or not self._has_nav_context():
            return 0.0
        walk = self.nav_walk(plane)
        mesh = getattr(walk, 'mesh', None) if walk is not None else None
        if mesh is None:
            if hasattr(self, 'nav_has_roof_above') and self.nav_has_roof_above(plane, stop.position, target.height):
                return 0.0
            return 0.0
        stop_h = float(target.height)
        above = []
        for tr in mesh.candidates(stop.position, radius=2.5):
            hy = float(mesh.height(tr, stop.position))
            if getattr(mesh, 'vertex_y', None) is not None and hasattr(mesh, 'triangles'):
                vy = mesh.vertex_y[mesh.triangles[tr]]
                hy = min(max(hy, float(vy.min())), float(vy.max()))
            if hy > stop_h + 3.5:
                above.append(hy)
        if above and min(above) - stop_h < 8.5:
            return 0.0
        if not above and hasattr(self, 'nav_has_roof_above') and self.nav_has_roof_above(plane, stop.position, stop_h):
            return 0.0
        def _clamped_hy(tr_idx):
            hy_v = float(mesh.height(tr_idx, stop.position))
            if getattr(mesh, 'vertex_y', None) is not None and hasattr(mesh, 'triangles'):
                vy_v = mesh.vertex_y[mesh.triangles[tr_idx]]
                hy_v = min(max(hy_v, float(vy_v.min())), float(vy_v.max()))
            return hy_v

        containing_below = [
            float(mesh.height(tr, stop.position))
            for tr in mesh.candidates(stop.position, radius=0.6)
            if mesh.contains(tr, stop.position) and float(mesh.height(tr, stop.position)) <= stop_h + 1.5
        ]
        below = [
            _clamped_hy(tr)
            for tr in mesh.candidates(stop.position, radius=1.5)
            if _clamped_hy(tr) <= stop_h + 1.5
        ]
        if containing_below:
            in_max = max(containing_below)
            # Use the actual containing floor directly underneath `stop.position` unless a distinct elevated balcony/
            # table layer (`> in_max + 2.5m`) sits right beside `stop.position` within 1.5m.
            if not below or max(below) <= in_max + 2.5:
                return max(0.0, stop_h - in_max)
        if not below:
            below = [
                _clamped_hy(tr)
                for tr in mesh.candidates(stop.position, radius=2.2)
                if _clamped_hy(tr) <= stop_h + 1.5
            ]
        if not below:
            return 0.0
        return max(0.0, stop_h - max(below))

    def _target_has_lower_ground(self, stop) -> bool:
        """True if NavMesh layers exist >= 3 m below `stop.target.height` within 4 m (bridge, roof, or cliff edge)."""
        target = getattr(stop, 'target', None)
        if target is None or not getattr(target, 'height', None):
            return False
        plane = getattr(target, 'plane', None) or getattr(getattr(self, 'minimap', None), 'plane', None)
        if not plane or not hasattr(self, 'nav_walk') or not self._has_nav_context():
            return False
        walk = self.nav_walk(plane)
        mesh = getattr(walk, 'mesh', None) if walk is not None else None
        if mesh is None:
            return False
        ys = [float(mesh.height(tr, stop.position)) for tr in mesh.candidates(stop.position, radius=4.0)]
        return any(y < float(target.height) - 3.0 for y in ys)

    def _has_upper_platform_surface(self, stop) -> bool:
        """
        True when an actual walkable upper NavMesh surface exists near `stop.target.height` (`±2.6 m` and
        `>= 2.5 m` above any lower ground floor). Returns False for vertical wall-mounted murals/mechanisms
        (e.g. `缺损壁画` `sp=6021060` at `缘岩山地 400298` / `狼嚎平原 400253`) and un-meshed boulder perches,
        preventing `collect_puzzle` from flying onto a `+13..+35 m` cliff roof above a ground-floor wall mural.
        """
        target = getattr(stop, 'target', None)
        if target is None or not getattr(target, 'height', None):
            return True
        if int(getattr(target, 'spawner', 0) or 0) == 6021060:
            return False
        plane = getattr(target, 'plane', None) or getattr(getattr(self, 'minimap', None), 'plane', None)
        if not plane or not hasattr(self, 'nav_walk') or not self._has_nav_context():
            return True
        walk = self.nav_walk(plane)
        mesh = getattr(walk, 'mesh', None) if walk is not None else None
        if mesh is None:
            return True
        stop_h = float(target.height)
        ys = [float(mesh.height(tr, stop.position)) for tr in mesh.candidates(stop.position, radius=3.5)]
        if not ys:
            return False
        lower_ys = [y for y in ys if y < stop_h - 2.5]
        min_up = (min(lower_ys) + 2.5) if lower_ys else (stop_h - 2.6)
        return any(y >= min_up and abs(y - stop_h) <= 2.6 for y in ys)

    def _find_inland_upper_pad(self, stop) -> Optional[tuple]:
        """
        For a cliff-lip target with a sheer drop underneath (`_target_has_lower_ground(stop)`), locate a
        flat, pure-upper NavMesh landing pad `2.8..5.5 m` inland from the cliff edge surrounded on all 8
        compass directions by solid upper NavMesh (`ring_r = 2.7 m` preferred, `1.9 m` fallback) and zero
        lower NavMesh triangles within `ring_r`.
        Landing deep on the inland plateau first (e.g. `(-254.5, 305.3)` SE of `迹影崖谷 400339`, `4.7 m`
        clear of both its North and West cliff drops) prevents incoming dismount carry from grazing any lip.
        """
        target = getattr(stop, 'target', None)
        if target is None or not getattr(target, 'height', None):
            return None
        plane = getattr(target, 'plane', None) or getattr(getattr(self, 'minimap', None), 'plane', None)
        if not plane or not hasattr(self, 'nav_walk') or not self._has_nav_context():
            return None
        walk = self.nav_walk(plane)
        mesh = getattr(walk, 'mesh', None) if walk is not None else None
        if mesh is None:
            return None
        stop_h = float(target.height)
        pos = stop.position
        lower_ys = [
            float(mesh.height(tr, pos))
            for tr in mesh.candidates(pos, radius=4.0)
            if float(mesh.height(tr, pos)) < stop_h - 2.2
        ]
        min_upper_y = max(stop_h - 3.5, max(lower_ys) + 1.5) if lower_ys else (stop_h - 4.0)
        # Require target itself (or within 1.1m) to sit on an upper NavMesh polygon >= min_upper_y;
        # un-meshed boulders/perches (e.g. wumi 300062 / 融冬湖 1139.5,1433.5) must drop directly onto stop.position!
        pos_up_ys = [
            float(mesh.height(tr, pos))
            for tr in mesh.candidates(pos, radius=1.1)
            if float(mesh.height(tr, pos)) >= min_upper_y and abs(float(mesh.height(tr, pos)) - stop_h) <= 3.0
        ]
        if not pos_up_ys:
            return None
        for ring_r in (2.7, 1.9, 0.85):
            ring_scored = []
            for r_m in (5.5, 4.2, 2.8, 1.6):
                if r_m < ring_r + 0.35:
                    continue
                valid = {}
                for deg in range(0, 360, 15):
                    rad = math.radians(deg)
                    pt = (float(pos[0] + r_m * math.sin(rad)), float(pos[1] + r_m * math.cos(rad)))
                    in_ys = [
                        float(mesh.height(tr, pt))
                        for tr in mesh.candidates(pt, radius=0.5)
                        if mesh.contains(tr, pt)
                    ]
                    up_ys = [y for y in in_ys if y >= min_upper_y and abs(y - stop_h) <= 4.0]
                    if not up_ys:
                        continue
                    pad_y = min(up_ys, key=lambda y: abs(y - stop_h))
                    near_roof = []
                    for tr in mesh.candidates(pt, radius=1.8):
                        hy = float(mesh.height(tr, pt))
                        if getattr(mesh, 'vertex_y', None) is not None:
                            vy = mesh.vertex_y[mesh.triangles[tr]]
                            hy = min(max(hy, float(vy.min())), float(vy.max()))
                        near_roof.append(hy)
                    if any(y > pad_y + 3.5 for y in near_roof):
                        continue
                    pt_has_underlayer = any(y < min_upper_y - 0.5 for y in in_ys)
                    if not pt_has_underlayer and hasattr(walk, 'cell_of') and hasattr(walk, 'classes'):
                        ci, cj = walk.cell_of(*pt)
                        if walk.contains(ci, cj) and int(walk.classes[cj, ci]) in (0, 2, 7):
                            continue
                    ring_ok = True
                    for rdeg in range(0, 360, 45):
                        rrad = math.radians(rdeg)
                        rpt = (pt[0] + ring_r * math.sin(rrad), pt[1] + ring_r * math.cos(rrad))
                        rys = [
                            float(mesh.height(tr, rpt))
                            for tr in mesh.candidates(rpt, radius=0.5)
                            if mesh.contains(tr, rpt)
                        ]
                        if not any(y >= min_upper_y - 0.5 and abs(y - stop_h) <= 4.5 for y in rys):
                            ring_ok = False
                            break
                    if not ring_ok:
                        continue
                    if hasattr(mesh, 'reaches') and not mesh.reaches(pt, pos, radius=1.5, heights=(pad_y, stop_h)):
                        continue
                    if hasattr(walk, 'plan') and not walk.plan(pt, pos, radius=0.72, heights=(pad_y, stop_h)).ok:
                        continue
                    valid[deg] = (pt, pad_y, not pt_has_underlayer)
                for deg, (pt, pad_y, solid_no_drop) in valid.items():
                    support = sum(1 for d2 in (-45, -30, -15, 0, 15, 30, 45) if ((deg + d2) % 360) in valid)
                    # Wide/solid plateaus prefer deeper inland `r_m`; narrow `ring_r < 1.5` pergola planks/beams
                    # over a drop (e.g. `弗利斯城 wumi 400254` at `(336.1, 802.4)`) prefer closer `r_m` (`1.6 m`).
                    r_pref = r_m if (solid_no_drop or ring_r >= 1.5) else -r_m
                    ring_scored.append((solid_no_drop, support, r_pref, -deg, (pt, pad_y)))
            if ring_scored:
                ring_scored.sort(reverse=True)
                return ring_scored[0][4]
        return None

    def _is_standing_on_overhead_roof(self, stop, here=None) -> bool:
        """
        True when the player is currently standing on an overhead roof / upper cliff (`> stop.target.height + 3.8 m`)
        above a lower hollow/canyon target (e.g. `雾叶密林 2610144` NE `y=131.5 m` cliff over `y=126.2 m` tree hollow,
        or `迹影崖谷 2610099` `y=228.6 m` cliff roof over `y=198.5 m` wall mural). Prevents false-positive `DONE`
        when 2D `(x, z)` distance is small while 3D elevation is on the roof above.
        """
        target = getattr(stop, 'target', None)
        if target is None or not getattr(target, 'height', None):
            return False
        stop_h = float(target.height)
        if here is None:
            here = getattr(getattr(self, 'minimap', None), 'position', None)
        cur_h = getattr(self, 'nav_height', None)
        h_at = getattr(self, 'nav_height_at', None)
        if cur_h is not None:
            if float(cur_h) > stop_h + 3.8 and (here is None or h_at is None or math.dist(here, h_at) <= 12.0):
                return True
            if (
                abs(float(cur_h) - stop_h) <= 3.0
                and here is not None
                and h_at is not None
                and math.dist(here, h_at) <= 8.0
            ):
                return False
        if here is None:
            return False
        plane = getattr(target, 'plane', None) or getattr(getattr(self, 'minimap', None), 'plane', None)
        if not plane or not hasattr(self, 'nav_walk') or not self._has_nav_context():
            return False
        walk = self.nav_walk(plane)
        mesh = getattr(walk, 'mesh', None) if walk is not None else None
        if mesh is None:
            return False
        has_vy = getattr(mesh, 'vertex_y', None) is not None and hasattr(mesh, 'triangles')
        here_ys = []
        for tr in mesh.candidates(here, radius=2.2):
            hy = float(mesh.height(tr, here))
            if has_vy:
                vy = mesh.vertex_y[mesh.triangles[tr]]
                hy = min(max(hy, float(vy.min())), float(vy.max()))
            here_ys.append(hy)
        return bool(here_ys and min(here_ys) > stop_h + 3.8)

    def _is_already_on_upper_plateau(self, stop, here=None) -> bool:
        """
        True when `here` already stands on a pure upper-layer NavMesh polygon matching `stop.target.height`
        with zero lower-layer NavMesh triangles within `2.0 m` (so an obstacle rock on the plateau must be
        walked around via `walk.plan` rather than misdiagnosed as a lower-canyon landing).
        """
        target = getattr(stop, 'target', None)
        if target is None or not getattr(target, 'height', None):
            return False
        if here is None:
            here = getattr(getattr(self, 'minimap', None), 'position', None)
        if here is None:
            return False
        plane = getattr(target, 'plane', None) or getattr(getattr(self, 'minimap', None), 'plane', None)
        if not plane or not hasattr(self, 'nav_walk') or not self._has_nav_context():
            return False
        walk = self.nav_walk(plane)
        mesh = getattr(walk, 'mesh', None) if walk is not None else None
        if mesh is None:
            return False
        stop_h = float(target.height)
        in_ys = [
            float(mesh.height(tr, here))
            for tr in mesh.candidates(here, radius=0.8)
            if mesh.contains(tr, here)
        ]
        if not any(abs(y - stop_h) <= 4.5 for y in in_ys):
            return False
        near_ys = [float(mesh.height(tr, here)) for tr in mesh.candidates(here, radius=4.0)]
        return not any(y < stop_h - 4.0 for y in near_ys)

    def _walk_upper_plateau(self, stop, threshold: float = 0.72, timeout: float = 9.0):
        """
        Walk from an inland upper-plateau landing onto `stop.position`, routing around any plateau obstacle
        rocks (`cls == 7`) via 3D height-pinned `walk.plan(..., heights=(here_y, stop_h))` when available.
        """
        from tasks.map.control.waypoint import Waypoint

        target = getattr(stop, 'target', None)
        here = getattr(getattr(self, 'minimap', None), 'position', None)
        plane = (
            getattr(target, 'plane', None)
            if target is not None else None
        ) or getattr(getattr(self, 'minimap', None), 'plane', None)
        self._last_plateau_waypoints = 1
        if (
            here is not None
            and plane
            and target is not None
            and getattr(target, 'height', None)
            and hasattr(self, 'nav_walk')
            and hasattr(self, 'config')
        ):
            walk = self.nav_walk(plane)
            mesh = getattr(walk, 'mesh', None) if walk is not None else None
            if walk is not None and mesh is not None and (hasattr(walk, 'mesh_route') or hasattr(walk, 'plan')):
                stop_h = float(target.height)
                in_ys = [
                    float(mesh.height(tr, here))
                    for tr in mesh.candidates(here, radius=1.0)
                    if mesh.contains(tr, here)
                ]
                up_ys = [y for y in in_ys if abs(y - stop_h) <= 4.5]
                here_y = min(up_ys, key=lambda y: abs(y - stop_h)) if up_ys else stop_h
                pts = []
                if hasattr(walk, 'mesh_route'):
                    mr = walk.mesh_route(here, stop.position, radius=1.35, heights=(here_y, stop_h))
                    if mr is not None and getattr(mr, 'status', '') == 'mesh':
                        pts = list(getattr(mr, 'points', ()) or ())
                if not pts and hasattr(walk, 'plan'):
                    planned = walk.plan(here, stop.position, radius=0.72, heights=(here_y, stop_h))
                    if getattr(planned, 'ok', False):
                        pts = list(getattr(planned, 'points', ()) or ())
                if len(pts) >= 2:
                    self._last_plateau_waypoints = len(pts) + 1
                    for mid in pts[:-1]:
                        self._nudge_goto(
                            Waypoint((float(mid[0]), float(mid[1])), threshold=1.05, speed='walk', timeout=7.5),
                            stop=None,
                        )
                if pts and 0.35 < math.dist(pts[-1], stop.position) <= 1.8:
                    self._nudge_goto(
                        Waypoint((float(pts[-1][0]), float(pts[-1][1])), threshold=0.85, speed='walk', timeout=6.5),
                        stop=None,
                    )
        return self._nudge_goto(
            Waypoint(tuple(stop.position), threshold=threshold, speed='walk', timeout=timeout),
            stop=stop,
        )

    def _find_unroofed_terrace_pad(self, stop):
        """
        When `stop` sits inside an overhanging roof / gazebo / alcove (`mesh` has a layer > `stop_h + 3.5 m`
        within `3.8 m`, e.g. `迹影崖谷 300104`, `3600106`, `3600756`, `缘岩山地 4000004`), find an unroofed
        terrace pad `2.6..6.6 m` (`1.5 m` fallback) away at `stop_h` that is genuinely connected on the 3D
        NavMesh (`reach_r = min(1.35, r_m * 0.65) < r_m`, never matching `pt` to itself across a solid wall!).
        """
        target = getattr(stop, 'target', None)
        if target is None or not getattr(target, 'height', None):
            return None
        plane = getattr(target, 'plane', None) or getattr(getattr(self, 'minimap', None), 'plane', None)
        if not plane or not hasattr(self, 'nav_walk') or not self._has_nav_context():
            return None
        walk = self.nav_walk(plane)
        mesh = getattr(walk, 'mesh', None) if walk is not None else None
        if mesh is None:
            return None
        stop_h = float(target.height)
        pos = stop.position
        stop_ys = []
        for tr in mesh.candidates(pos, radius=3.8):
            hy = float(mesh.height(tr, pos))
            if getattr(mesh, 'vertex_y', None) is not None and hasattr(mesh, 'triangles'):
                vy = mesh.vertex_y[mesh.triangles[tr]]
                hy = min(max(hy, float(vy.min())), float(vy.max()))
            stop_ys.append(hy)
        if not any(y > stop_h + 3.5 for y in stop_ys):
            return None
        for radii in ((2.6, 3.8, 5.2, 6.6), (1.4, 0.85)):
            cands = []
            for r_m in radii:
                reach_r = min(1.35, r_m * 0.72)
                for deg in range(0, 360, 15):
                    rad = math.radians(deg)
                    pt = (float(pos[0] + r_m * math.sin(rad)), float(pos[1] + r_m * math.cos(rad)))
                    in_ys = [
                        float(mesh.height(tr, pt))
                        for tr in mesh.candidates(pt, radius=0.5)
                        if mesh.contains(tr, pt)
                    ]
                    up_ys = [y for y in in_ys if abs(y - stop_h) <= 3.5]
                    if not up_ys:
                        continue
                    pad_y = min(up_ys, key=lambda y: abs(y - stop_h))
                    # Reject roof pillar cutouts (e.g. (198.9, 599.9) under y=127m roof): no triangle within 1.3m
                    # (clamped to vertex_y) may sit > pad_y + 3.5m overhead, and prefer pads clear to 2.8m (`wide_sky`).
                    near_roof = False
                    wide_sky = True
                    for tr in mesh.candidates(pt, radius=2.8):
                        hy = float(mesh.height(tr, pt))
                        if getattr(mesh, 'vertex_y', None) is not None and hasattr(mesh, 'triangles'):
                            vy = mesh.vertex_y[mesh.triangles[tr]]
                            hy = min(max(hy, float(vy.min())), float(vy.max()))
                        if hy > pad_y + 3.5:
                            wide_sky = False
                            if tr in mesh.candidates(pt, radius=1.3):
                                near_roof = True
                                break
                    if near_roof:
                        continue
                    if hasattr(mesh, 'reaches') and not mesh.reaches(pt, pos, radius=reach_r, heights=(pad_y, stop_h)):
                        continue
                    if hasattr(walk, 'mesh_route'):
                        mr = walk.mesh_route(pt, pos, radius=reach_r, heights=(pad_y, stop_h))
                        if mr is None or getattr(mr, 'status', '') != 'mesh':
                            continue
                    elif hasattr(walk, 'plan') and not walk.plan(pt, pos, radius=reach_r, heights=(pad_y, stop_h)).ok:
                        continue
                    ring_probe = min(1.0, max(0.45, r_m * 0.55))
                    solid = 0
                    for cdeg in range(0, 360, 45):
                        crad = math.radians(cdeg)
                        cpt = (pt[0] + ring_probe * math.sin(crad), pt[1] + ring_probe * math.cos(crad))
                        if any(
                            abs(float(mesh.height(tr, cpt)) - pad_y) <= 2.5
                            for tr in mesh.candidates(cpt, radius=0.4)
                            if mesh.contains(tr, cpt)
                        ):
                            solid += 1
                    cands.append((int(wide_sky), solid, -r_m, -deg, pt, pad_y))
            if cands:
                cands.sort(reverse=True)
                return cands[0][4], cands[0][5]
        return None

    def _climb_to_upper_platform(self, stop, threshold: float = 0.8) -> bool:
        prev_detour = getattr(self, 'chest_detour', False)
        self.chest_detour = True
        try:
            return self._climb_to_upper_platform_inner(stop, threshold=threshold)
        finally:
            self.chest_detour = prev_detour

    def _climb_to_upper_platform_inner(self, stop, threshold: float = 0.8) -> bool:
        """
        Recover when the player landed on a lower NavMesh layer underneath an upper-platform /
        treehouse / stone-arch / cliff-top collectible (`stop.target.height`):
        1. Step ~10-24 m laterally along a ray verified against the NavMesh at 45%/75%/100% distance
           so takeoff never bonks an overhanging arch/canopy (e.g. `迹影崖谷 400314`).
        2. Re-measure the actual NavMesh floor height at the post-step takeoff coordinate `here` and
           anchor `self.nav_height = min(lower_y, here_lower_y)` so stepping down an adjacent ledge
           still climbs the full vertical gap to `stop.target.height`.
        3. When a wide inland upper plateau exists (`_find_inland_upper_pad`), drop-land onto that safe
           inland pad first and gently walk onto `stop.position`; otherwise drop-land directly onto `stop`.
        """
        import time as _time
        from tasks.map.control.waypoint import Waypoint

        target = getattr(stop, 'target', None)
        stop_h = float(target.height) if (target is not None and getattr(target, 'height', None)) else None
        plane = getattr(target, 'plane', None) or getattr(getattr(self, 'minimap', None), 'plane', None)
        here = getattr(getattr(self, 'minimap', None), 'position', None)

        inland_pad = self._find_inland_upper_pad(stop)
        if inland_pad is None:
            inland_pad = self._find_unroofed_terrace_pad(stop)
        if (
            inland_pad is None
            and plane
            and stop_h is not None
            and self._has_upper_platform_surface(stop)
            and hasattr(self, 'world_open_air_lip')
        ):
            lip_res = self.world_open_air_lip(plane, stop.position, stop_h, radius=2.5)
            if lip_res is not None and abs(float(lip_res[1]) - stop_h) <= 2.6:
                inland_pad = (lip_res[0], lip_res[1])
        aim_xy = inland_pad[0] if inland_pad is not None else stop.position
        aim_h = float(inland_pad[1]) if inland_pad is not None else stop_h

        lower_y = None
        clear_bearing = None
        alt_clear_bearing = None
        takeoff_route_pts = None
        walk = None
        mesh = None
        if plane and stop_h is not None and hasattr(self, 'nav_walk') and self._has_nav_context():
            walk = self.nav_walk(plane)
            mesh = getattr(walk, 'mesh', None) if walk is not None else None
            if mesh is not None:
                ys = [float(mesh.height(tr, stop.position)) for tr in mesh.candidates(stop.position, radius=4.0)]
                lower_ys = [y for y in ys if y < stop_h - 2.5]
                if lower_ys:
                    lower_y = min(lower_ys)
                    dh = stop_h - lower_y
                    step_dist = 24.0 if dh > 100.0 else (18.0 if dh > 35.0 else (14.0 if dh > 14.0 else 10.0))
                    origin = here if here is not None else stop.position
                    best_rays = []
                    for deg in range(0, 360, 15):
                        rad = math.radians(deg)
                        ray_ok = True
                        end_min = lower_y
                        clean_ground = True
                        for frac in (0.45, 0.75, 1.0):
                            probe = (
                                origin[0] + frac * step_dist * math.sin(rad),
                                origin[1] + frac * step_dist * math.cos(rad),
                            )
                            pys = [float(mesh.height(tr, probe)) for tr in mesh.candidates(probe, radius=2.0)]
                            if not pys or max(pys) > lower_y + 4.5:
                                ray_ok = False
                                break
                            if hasattr(walk, 'cell_of') and hasattr(walk, 'classes'):
                                ci, cj = walk.cell_of(*probe)
                                if walk.contains(ci, cj) and int(walk.classes[cj, ci]) in (0, 2, 7):
                                    clean_ground = False
                            if frac == 1.0:
                                end_min = min(pys)
                        if ray_ok:
                            end_pt = (
                                origin[0] + step_dist * math.sin(rad),
                                origin[1] + step_dist * math.cos(rad),
                            )
                            ground_connected = (
                                not hasattr(mesh, 'reaches')
                                or bool(mesh.reaches(origin, end_pt, radius=2.2, heights=(lower_y, end_min)))
                            )
                            chord_clear = True
                            if aim_h is not None:
                                for ck in range(1, 7):
                                    ct = ck / 7.0
                                    cm = (
                                        end_pt[0] + (aim_xy[0] - end_pt[0]) * ct,
                                        end_pt[1] + (aim_xy[1] - end_pt[1]) * ct,
                                    )
                                    for tr_c in mesh.candidates(cm, radius=1.3):
                                        chy = float(mesh.height(tr_c, cm))
                                        if getattr(mesh, 'vertex_y', None) is not None and hasattr(mesh, 'triangles'):
                                            vy = mesh.vertex_y[mesh.triangles[tr_c]]
                                            chy = min(max(chy, float(vy.min())), float(vy.max()))
                                        if chy > aim_h + 3.5:
                                            chord_clear = False
                                            break
                                    if not chord_clear:
                                        break
                            drop_pen = abs(end_min - lower_y)
                            best_rays.append(
                                (ground_connected, chord_clear, clean_ground, drop_pen <= 6.0, -drop_pen, float(deg))
                            )
                    if best_rays and best_rays[0][0]:
                        best_rays.sort(reverse=True)
                        clear_bearing = best_rays[0][5]
                        for br in best_rays[1:]:
                            if br[0] and abs(((br[5] - clear_bearing + 180.0) % 360.0) - 180.0) >= 25.0:
                                alt_clear_bearing = br[5]
                                break
                    else:
                        # Walled courtyard room or wide overhanging sky island (e.g. 迹影崖谷 300104 ground-floor
                        # room at (194.7, 595.3, y=109.2) or 倚风林地 y=276.4m island): prefer a ground-connected
                        # 3D NavMesh walk (`walk.mesh_route`) out the doorway to open sky before falling back to rays.
                        if hasattr(walk, 'mesh_route') and hasattr(self, '_goto'):
                            route_pads = []
                            for cand_dist in (10.0, 15.0, 21.0, 28.0):
                                for deg in range(0, 360, 15):
                                    rad = math.radians(deg)
                                    end_pt = (
                                        float(origin[0] + cand_dist * math.sin(rad)),
                                        float(origin[1] + cand_dist * math.cos(rad)),
                                    )
                                    end_pys = [
                                        float(mesh.height(tr, end_pt)) for tr in mesh.candidates(end_pt, radius=2.8)
                                    ]
                                    if not end_pys:
                                        continue
                                    end_min = min(end_pys)
                                    if max(end_pys) > end_min + 3.5 or abs(end_min - lower_y) > 7.5:
                                        continue
                                    mr = walk.mesh_route(origin, end_pt, radius=2.0, heights=(lower_y, end_min))
                                    mr_pts = getattr(mr, 'points', None) if mr is not None else None
                                    if getattr(mr, 'status', '') != 'mesh' or not mr_pts:
                                        continue
                                    chord_clear = True
                                    if aim_h is not None:
                                        has_vy = (
                                            getattr(mesh, 'vertex_y', None) is not None
                                            and hasattr(mesh, 'triangles')
                                        )
                                        for ck in range(1, 7):
                                            ct = ck / 7.0
                                            cm = (
                                                end_pt[0] + (aim_xy[0] - end_pt[0]) * ct,
                                                end_pt[1] + (aim_xy[1] - end_pt[1]) * ct,
                                            )
                                            for tr_c in mesh.candidates(cm, radius=1.3):
                                                chy = float(mesh.height(tr_c, cm))
                                                if has_vy:
                                                    vy = mesh.vertex_y[mesh.triangles[tr_c]]
                                                    chy = min(max(chy, float(vy.min())), float(vy.max()))
                                                if chy > aim_h + 3.5:
                                                    chord_clear = False
                                                    break
                                            if not chord_clear:
                                                break
                                    route_pads.append(
                                        (chord_clear, -len(mr_pts), -cand_dist, float(deg), list(mr_pts))
                                    )
                                if any(rp[0] for rp in route_pads):
                                    break
                            if route_pads:
                                route_pads.sort(reverse=True)
                                clear_bearing = route_pads[0][3]
                                takeoff_route_pts = route_pads[0][4]
                        if takeoff_route_pts is None:
                            if best_rays:
                                best_rays.sort(reverse=True)
                                clear_bearing = best_rays[0][5]
                                if len(best_rays) >= 2:
                                    alt_clear_bearing = best_rays[1][5]
                            else:
                                escape_rays = []
                                for cand_dist in (16.0, 24.0, 34.0, 44.0):
                                    for deg in range(0, 360, 15):
                                        rad = math.radians(deg)
                                        end_pt = (
                                            origin[0] + cand_dist * math.sin(rad),
                                            origin[1] + cand_dist * math.cos(rad),
                                        )
                                        end_pys = [
                                            float(mesh.height(tr, end_pt)) for tr in mesh.candidates(end_pt, radius=2.0)
                                        ]
                                        if not end_pys or max(end_pys) > lower_y + 6.0:
                                            continue
                                        end_min_y = min(end_pys)
                                        ground_ok = not hasattr(mesh, 'reaches') or bool(
                                            mesh.reaches(origin, end_pt, radius=2.2, heights=(lower_y, end_min_y))
                                        )
                                        clean_ground = True
                                        for frac in (0.45, 0.75, 1.0):
                                            probe = (
                                                origin[0] + frac * cand_dist * math.sin(rad),
                                                origin[1] + frac * cand_dist * math.cos(rad),
                                            )
                                            if hasattr(walk, 'cell_of') and hasattr(walk, 'classes'):
                                                ci, cj = walk.cell_of(*probe)
                                                if walk.contains(ci, cj) and int(walk.classes[cj, ci]) in (0, 2, 7):
                                                    clean_ground = False
                                        drop_pen = abs(min(end_pys) - lower_y)
                                        escape_rays.append(
                                            (ground_ok, clean_ground, -cand_dist, -drop_pen, float(deg), cand_dist)
                                        )
                                    if any(er[0] for er in escape_rays):
                                        break
                                if escape_rays:
                                    escape_rays.sort(reverse=True)
                                    clear_bearing = escape_rays[0][4]
                                    step_dist = escape_rays[0][5]
                                    if len(escape_rays) >= 2 and escape_rays[1][0]:
                                        alt_clear_bearing = escape_rays[1][4]

        if lower_y is not None and takeoff_route_pts and hasattr(self, '_goto'):
            logger.info(
                f'Upper-platform climb for {stop}: lower_y={lower_y:.1f}m -> target_y={stop_h:.1f}m '
                f'(+{stop_h - lower_y:.1f}m), walking {len(takeoff_route_pts)}-pt 3D mesh route to open sky '
                f'({takeoff_route_pts[-1][0]:.1f}, {takeoff_route_pts[-1][1]:.1f}) before takeoff'
            )
            for idx_pt, rpt in enumerate(takeoff_route_pts):
                is_last = idx_pt == len(takeoff_route_pts) - 1
                self._goto(
                    Waypoint(
                        (float(rpt[0]), float(rpt[1])),
                        threshold=1.5 if is_last else 2.2,
                        speed='walk' if is_last else 'run',
                        timeout=7.5,
                    ),
                    end=is_last,
                )
            here = getattr(getattr(self, 'minimap', None), 'position', here)
        elif lower_y is not None and hasattr(self, 'joystick'):
            step_b = clear_bearing
            if step_b is None:
                cam = getattr(getattr(getattr(self, 'minimap', None), 'result', None), 'camera', None)
                step_b = ((float(cam) + 180.0) % 360.0) if cam is not None else 180.0
            logger.info(
                f'Upper-platform climb for {stop}: lower_y={lower_y:.1f}m -> target_y={stop_h:.1f}m '
                f'(+{stop_h - lower_y:.1f}m), stepping clear bearing {step_b:.0f}° before takeoff'
            )
            hold_s = max(1.8, min(5.5, (step_dist / 4.8) if lower_ys else 1.8))
            min_moved = max(4.5, (step_dist * 0.55) if lower_ys else 4.5)
            before_step = here
            for step_try in range(2):
                if step_try == 0:
                    try_b = step_b
                elif alt_clear_bearing is not None:
                    try_b = alt_clear_bearing
                elif clear_bearing is None:
                    try_b = (step_b + 90.0 * step_try) % 360.0
                else:
                    break
                with self.joystick:
                    self.joystick.hold(try_b, hold_s, run=True)
                if hasattr(self, 'minimap'):
                    self.minimap.update(self.device.screenshot())
                    here = getattr(self.minimap, 'position', here)
                # Closed-loop displacement check (immune to CloudWeb input latency or obstacle snag)
                if before_step is None or here is None or math.dist(before_step, here) >= min_moved:
                    break
        if lower_y is not None:
            true_start_y = lower_y
            if mesh is not None and here is not None and stop_h is not None:
                here_ys = [
                    float(mesh.height(tr, here))
                    for tr in mesh.candidates(here, radius=2.5)
                    if float(mesh.height(tr, here)) < stop_h - 2.5
                ]
                if here_ys:
                    true_start_y = min(lower_y, min(here_ys))
            # Force true post-step lower-layer altitude so _goto_fly climbs the full vertical gap
            if hasattr(self, 'nav_height'):
                self.nav_height = true_start_y
                if hasattr(self, 'nav_height_at') and here is not None:
                    self.nav_height_at = tuple(here)

        def _fly_with_retry(wp):
            r = self._goto_fly(wp, end=True)
            if r == ['no_fly'] and hasattr(self, 'joystick'):
                alt_b = ((clear_bearing or 180.0) + 120.0) % 360.0
                logger.info(f'Upper-platform climb for {stop}: takeoff obstructed, stepping 2.0s bearing {alt_b:.0f}°')
                with self.joystick:
                    self.joystick.hold(alt_b, 2.0, run=True)
                self.nav_fly_refused = None
                r = self._goto_fly(wp, end=True)
            return r

        def _try_roof_to_terrace_step_down(shelf_xy, shelf_y) -> bool:
            """
            Recover when `_goto_fly` onto a 2nd-floor balcony/terrace pad (`shelf_y`, e.g. `迹影崖谷 300104`
            at `y=116.4m`) drop-lands onto an adjacent higher roof eave (`y=125.1m` at `(195.4, 600.1)`) and
            reports `['stuck']`: verify a `y ~ shelf_y` terrace shelf exists along the step-off vector and
            gently walk off the eave down onto `shelf_xy`.
            """
            landed_xy = getattr(getattr(self, 'minimap', None), 'position', None)
            cur_h = getattr(self, 'nav_height', None)
            if (
                landed_xy is None
                or cur_h is None
                or shelf_y is None
                or not (float(shelf_y) + 3.5 < float(cur_h) <= float(shelf_y) + 15.0)
                or math.dist(landed_xy, shelf_xy) > 9.0
            ):
                return False
            if mesh is not None:
                has_shelf = False
                for frac in (0.5, 0.75, 1.0):
                    probe = (
                        landed_xy[0] + (shelf_xy[0] - landed_xy[0]) * frac,
                        landed_xy[1] + (shelf_xy[1] - landed_xy[1]) * frac,
                    )
                    if any(
                        abs(float(mesh.height(tr, probe)) - float(shelf_y)) <= 3.5
                        for tr in mesh.candidates(probe, radius=1.0)
                        if mesh.contains(tr, probe)
                    ):
                        has_shelf = True
                        break
                if not has_shelf:
                    return False
            logger.info(
                f'Upper-platform climb for {stop}: stepping down from adjacent roof '
                f'({landed_xy[0]:.1f}, {landed_xy[1]:.1f}, y={float(cur_h):.1f}m) onto terrace '
                f'({shelf_xy[0]:.1f}, {shelf_xy[1]:.1f}, y={float(shelf_y):.1f}m)'
            )
            if hasattr(self, 'ensure_on_foot'):
                self.ensure_on_foot()
            self._nudge_goto(
                Waypoint(tuple(shelf_xy), threshold=max(float(threshold), 0.95), speed='walk', timeout=8.0),
                stop=None,
            )
            after_step = getattr(getattr(self, 'minimap', None), 'position', None)
            if after_step is None or math.dist(after_step, shelf_xy) > 2.6:
                return False
            if mesh is not None:
                shelf_has_up = any(
                    abs(float(mesh.height(tr, shelf_xy)) - float(shelf_y)) <= 3.5
                    for tr in mesh.candidates(shelf_xy, radius=1.2)
                )
                after_has_up = any(
                    abs(float(mesh.height(tr, after_step)) - float(shelf_y)) <= 3.5
                    for tr in mesh.candidates(after_step, radius=1.0)
                )
                if shelf_has_up and not after_has_up:
                    return False
            if hasattr(self, 'nav_height_set'):
                self.nav_height_set(float(shelf_y), after_step)
            elif hasattr(self, 'nav_height'):
                self.nav_height = float(shelf_y)
            return True

        if inland_pad is not None:
            pad_xy, pad_y = inland_pad
            pad_thresh = 1.2
            if mesh is not None:
                pad_in_ys = [
                    float(mesh.height(tr, pad_xy))
                    for tr in mesh.candidates(pad_xy, radius=0.6)
                    if mesh.contains(tr, pad_xy)
                ]
                if any(y < pad_y - 3.0 for y in pad_in_ys):
                    pad_thresh = 0.75
            logger.info(
                f'Upper-platform climb for {stop}: landing on inland upper plateau '
                f'({pad_xy[0]:.1f}, {pad_xy[1]:.1f}, y={pad_y:.1f}m) before walking onto cliff lip'
            )
            res = _fly_with_retry(Waypoint(pad_xy, threshold=pad_thresh, height=pad_y))
            if res != ['arrive'] and not _try_roof_to_terrace_step_down(pad_xy, pad_y):
                return False
            after_pad = getattr(getattr(self, 'minimap', None), 'position', None)
            pad_tol = 2.6
            if mesh is not None and after_pad is not None:
                ap_ys = [
                    float(mesh.height(tr, after_pad))
                    for tr in mesh.candidates(after_pad, radius=0.6)
                    if mesh.contains(tr, after_pad)
                ]
                if ap_ys and any(abs(y - pad_y) <= 3.0 for y in ap_ys) and not any(y < pad_y - 3.0 for y in ap_ys):
                    pad_tol = 3.4
            if after_pad is not None and math.dist(after_pad, pad_xy) > pad_tol:
                logger.warning(
                    f'Upper-platform climb for {stop}: inland pad landing missed by '
                    f'{math.dist(after_pad, pad_xy):.1f}m (>{pad_tol:.1f}m), rejecting lower-ground walk'
                )
                return False
            if hasattr(self, 'ensure_on_foot'):
                self.ensure_on_foot()
            walk_t0 = _time.time()
            self._walk_upper_plateau(stop, threshold=max(threshold, 0.72), timeout=9.0)
            walk_dt = _time.time() - walk_t0
            after = getattr(getattr(self, 'minimap', None), 'position', None)
            stop_kind = getattr(stop, 'kind', '') or getattr(target, 'kind', '')
            if stop_kind in PUZZLE_OBJECT_KINDS:
                accept_tol = max(float(threshold) + 2.3, 3.8)
            elif stop_kind == 'wumi':
                accept_tol = max(float(threshold) + 1.65, 2.75)
            else:
                accept_tol = max(float(threshold) + 0.55, 1.65)
            if after is not None and math.dist(after, stop.position) > accept_tol:
                return False
            if mesh is not None and stop_h is not None and after is not None:
                pos_has_up = any(
                    abs(float(mesh.height(tr, stop.position)) - stop_h) <= 3.5
                    for tr in mesh.candidates(stop.position, radius=1.3)
                )
                after_has_up = any(
                    abs(float(mesh.height(tr, after)) - stop_h) <= 3.5
                    for tr in mesh.candidates(after, radius=1.0)
                )
                if pos_has_up and not after_has_up:
                    logger.warning(
                        f'Upper-platform climb for {stop}: ended at {after} off upper NavMesh layer '
                        f'(y~{stop_h:.1f}m), rejecting lower-floor wall stall'
                    )
                    return False
            if (
                getattr(self, '_last_plateau_waypoints', 1) < 3
                and walk_dt > 13.5
                and (after is None or math.dist(after, stop.position) > float(threshold) + 0.35)
            ):
                return False
            return True

        res = _fly_with_retry(Waypoint(tuple(stop.position), threshold=threshold, height=stop_h))
        if res == ['arrive'] or _try_roof_to_terrace_step_down(stop.position, stop_h):
            return True
        # Precision low-speed hover-glide fallback for narrow un-meshed pillars/boulders (e.g. `狼嚎平原 400262`)
        # when high-speed `_goto_fly` orbits around the 1.2m crown and lands on the surrounding base:
        here_miss = getattr(getattr(self, 'minimap', None), 'position', None)
        d_miss = math.dist(here_miss, stop.position) if here_miss is not None else math.inf
        base_y_est = float(getattr(self, 'nav_height', None) or lower_y or (stop_h - 6.0 if stop_h else 0.0))
        dh_perch = (float(stop_h) - base_y_est) if stop_h is not None else 5.0
        if (
            not self._has_upper_platform_surface(stop)
            and stop_h is not None
            and 1.2 < d_miss <= 14.5
            and 1.5 <= dh_perch <= 16.5
            and hasattr(self, 'fly_takeoff')
            and hasattr(self, 'joystick')
        ):
            if hasattr(self, 'ensure_on_foot'):
                self.ensure_on_foot()
            here_miss = getattr(getattr(self, 'minimap', None), 'position', here_miss)
            d_miss = math.dist(here_miss, stop.position) if here_miss is not None else d_miss
            climb_p = min(max((dh_perch + 2.4) / 3.8, 1.5), 6.5)
            logger.info(
                f'Upper-platform climb for {stop}: precision slow hover-glide {d_miss:.1f}m '
                f'(+{dh_perch:.1f}m, climb={climb_p:.1f}s) onto un-meshed perch'
            )
            if here_miss is not None and self.fly_takeoff(climb_s=climb_p):
                if hasattr(self.minimap, 'update') and hasattr(self.device, 'screenshot'):
                    mm_pos = None
                    mm_cam = None
                    for _ in range(3):
                        mm_p = self.minimap.update(self.device.screenshot())
                        mm_pos = getattr(mm_p, 'position', None)
                        mm_cam = getattr(mm_p, 'camera', None)
                        if mm_pos is not None:
                            break
                    if mm_pos is not None:
                        here_miss = mm_pos
                        d_miss = math.dist(here_miss, stop.position)
                    if mm_cam is not None:
                        self.joystick.camera = mm_cam
                brg_p = math.degrees(
                    math.atan2(float(stop.position[0] - here_miss[0]), float(stop.position[1] - here_miss[1]))
                ) % 360.0
                # Subtract ~2.2m forward dismount carry so quick `fly_land` drops onto the crown rather than past it
                glide_m = max(0.0, d_miss - 2.2)
                hold_p = min(max(glide_m / 4.9, 0.24), 2.5)
                with self.joystick:
                    self.joystick.hold(brg_p, hold_p, run=False)
                if hasattr(self, 'fly_land'):
                    self.fly_land(dismount=True, quick=True, drop_height=1.5)
                elif hasattr(self, 'ensure_on_foot'):
                    self.ensure_on_foot()
                after_p = getattr(getattr(self, 'minimap', None), 'position', None)
                if after_p is not None and math.dist(after_p, stop.position) <= max(float(threshold) + 0.85, 1.55):
                    if hasattr(self, 'nav_height_set'):
                        self.nav_height_set(float(stop_h), after_p)
                    elif hasattr(self, 'nav_height'):
                        self.nav_height = float(stop_h)
                    return True
        return False

    # Rail-moving Astraxioms (`ast_astraxiom_rail_move.asset` in `world_blueprint.json`, decoded from Unity
    # `railgroup_180041..180048, 180061..180063.asset`): approaching `stop_points[0]` fires `RailTrigger`, moving
    # the orb along its spline to each intermediate stop in `railStringParam#<rail_id>;<stops>` and only unlocking
    # `interactOp 10040` pickup at `stop_points[-1]` (`EntityResetOnPlayerLeaveRange = 100m` forbids teleporting!).
    ASTRAXIOM_RAIL_STOPS: dict[tuple[int, int], tuple[tuple[float, float, float], ...]] = {
        (100000, 400302): ((379.31, 182.53, 105.39), (392.22, 164.03, 97.43)),
        (100000, 400303): ((278.67, 244.53, 123.75), (225.24, 221.79, 104.15)),
        (100000, 2610123): ((-325.17, 179.37, -111.41), (-315.72, 151.93, -117.83)),
        (100000, 2610125): ((-558.74, 128.70, -110.72), (-644.70, 130.87, -134.42)),
        (100000, 5400020): ((-2.61, 124.09, -623.79), (-83.07, 121.73, -634.46)),
        (100000, 5400021): ((64.41, 150.49, -709.35), (74.28, 132.61, -715.81), (112.29, 142.49, -701.02)),
        (100000, 5400022): ((63.21, 162.08, -759.33), (85.78, 170.41, -753.60), (105.05, 185.90, -740.36)),
        (100000, 5400023): ((170.03, 176.15, -643.04), (183.91, 180.27, -595.80), (143.32, 181.21, -593.02)),
        (101000, 1301301): ((-170.14, 266.92, 1222.94), (-179.93, 266.92, 1247.46), (-178.10, 266.92, 1272.05)),
        (101000, 2500144): ((-195.40, 356.38, 1002.89), (-145.89, 356.51, 991.74), (-130.86, 328.77, 1062.72)),
        (101000, 2500156): ((286.44, 249.35, 733.10), (190.31, 262.37, 712.87)),
    }

    # Mid-air archway 星律 floating inside an open East-West aqueduct arch beneath a sealed stone bridge deck
    # (`101.npz idx=268`: 4.0m wide x 13.6m tall arch window at z=216.2..220.2, y=280.0..293.6, sealed above by
    #  y=294.9..300.5m bridge deck and 6.3m above broken y=279.8m lower cap):
    # `(plane_id, object_id): (rooftop_stage_xy, rooftop_y, east_entry_xy, west_exit_xy, arch_y)`
    ARCHWAY_FLY_ASTRAXIOMS: dict[
        tuple[int, int],
        tuple[tuple[float, float], float, tuple[float, float], tuple[float, float], float],
    ] = {
        (101000, 400774): ((285.2, 224.0), 300.44, (295.0, 218.4), (275.0, 218.4), 286.1),
    }

    def _archway_stage_stop(self, stop, plane_hint: int = 0):
        """Return a rooftop open-sky staging `(RouteStop, arch_spec)` when `stop` is in `ARCHWAY_FLY_ASTRAXIOMS`."""
        tgt = getattr(stop, 'target', None)
        if tgt is None:
            return None
        pid = int(getattr(tgt, 'plane', 0) or plane_hint or getattr(getattr(self, 'minimap', None), 'plane', 0) or 0)
        oid = int(getattr(tgt, 'object_id', 0) or 0)
        spec = self.ARCHWAY_FLY_ASTRAXIOMS.get((pid, oid))
        if spec is None:
            return None
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget

        stage_xy, stage_y, _, _, _ = spec
        stage_tgt = RouteTarget(
            stage_xy,
            'astraxiom',
            oid,
            int(getattr(tgt, 'spawner_id', 8001700) or 8001700),
            pid,
            height=float(stage_y),
            region=int(getattr(tgt, 'region', 0) or 0),
        )
        return RouteStop(position=stage_xy, kind='astraxiom', target=stage_tgt), spec

    def _collect_archway_astraxiom(self, stop, arch_spec) -> str:
        """
        Collect a mid-air bridge-archway 星律 (e.g. `101000:400774` at `(285.3, 218.4, y=286.1)`) by launching
        from the open-sky bridge deck (`y=300.44m`), flying out to `east_entry_xy` (`end=False`), descending to
        `arch_y` (`286.1m` inside the `y=280.0..293.6m` arch window), and cruising level West-to-East through
        `stop.position` without climbing back over the bridge deck.
        """
        from tasks.map.control.waypoint import FlyMotion, GotoController, Waypoint
        import time

        stage_xy, stage_y, east_xy, west_xy, arch_y = arch_spec
        can_fly = (
            self.is_in_main()
            and self._has_nav_context()
            and hasattr(self, '_goto_fly')
            and hasattr(self, 'fly_takeoff')
            and hasattr(self, 'nav_fly_allowed')
            and self.nav_fly_allowed()
        )
        if not can_fly:
            return self._collect_single_astraxiom_point(stop)

        here = getattr(getattr(self, 'minimap', None), 'position', None)
        plane_id = int(
            (getattr(stop.target, 'plane', 0) if getattr(stop, 'target', None) is not None else 0)
            or getattr(getattr(self, 'minimap', None), 'plane', 0)
            or 0
        )
        cur_y = float(stage_y)
        if here is not None and plane_id and hasattr(self, 'nav_walk'):
            walk = self.nav_walk(plane_id)
            mesh = getattr(walk, 'mesh', None) if walk is not None else None
            if mesh is not None:
                in_ys = [
                    float(mesh.height(tr, here))
                    for tr in mesh.candidates(here, radius=1.2)
                    if mesh.contains(tr, here)
                ]
                if in_ys:
                    ref_h = getattr(self, 'nav_height', None)
                    cur_y = min(in_ys, key=lambda y: abs(y - float(ref_h if ref_h is not None else stage_y)))

        logger.info(
            f'Archway astraxiom at {stop}: staging from ({(here or stage_xy)[0]:.1f}, {(here or stage_xy)[1]:.1f}, '
            f'y={cur_y:.1f}m) -> east window entry ({east_xy[0]:.1f}, {east_xy[1]:.1f}, arch_y={arch_y:.1f}m)'
        )
        if not (hasattr(self, 'is_flying') and self.is_flying()):
            if not self.fly_takeoff(climb_s=0.3):
                return FAILED

        fly_entry = self._goto_fly(Waypoint(east_xy, threshold=2.0, height=cur_y, speed='run'), climb_s=0.0, end=False)
        if fly_entry != ['arrive'] and not (hasattr(self, 'is_flying') and self.is_flying()):
            if not self.fly_takeoff(climb_s=0.3):
                return FAILED

        air_y = cur_y + 2.8
        dy = arch_y - air_y
        joystick = getattr(self, 'joystick', None)
        if joystick is not None:
            joystick.release()
            joystick.fly_vertical_release()

        def _hold_fly_vertical(down: bool, sec: float) -> None:
            fn = getattr(joystick, 'fly_down_hold' if down else 'fly_up_hold', None) if joystick is not None else None
            if fn is None or sec <= 0.15:
                return
            dt = Timer(sec, count=2).start()
            fn(True)
            try:
                for _ in self.loop(timeout=sec + 3.0):
                    if hasattr(joystick, 'action_keepalive'):
                        joystick.action_keepalive()
                    if dt.reached():
                        break
            finally:
                joystick.fly_vertical_release()

        base_desc_s = min(max((-dy) / 4.0, 1.2), 7.5) if dy < -1.2 else 0.0
        # 4-pass multi-altitude bracket inside the 13.6m-tall archway window (y=280.0..293.6m around y=286.1m)
        # so actual mount descent-rate variation (2.8..5.8 m/s) still intersects the 0.6m orb hitbox cleanly.
        pass_plan = (
            (west_xy, -0.60 * base_desc_s if base_desc_s > 0 else 0.0),
            (east_xy, -0.32 * base_desc_s if base_desc_s > 0 else 0.0),
            (west_xy, -0.30 * base_desc_s if base_desc_s > 0 else 0.0),
            (east_xy, +0.46 * base_desc_s if base_desc_s > 0 else 0.0),
        )
        if dy > 1.2 and hasattr(self, '_fly_climb_pulse'):
            climb_s = min(max(dy / 4.0, 0.5), 24.0)
            logger.info(f'Archway astraxiom at {stop}: hover-climbing {climb_s:.2f}s ({air_y:.1f}m -> {arch_y:.1f}m)')
            self._fly_climb_pulse(climb_s)

        if hasattr(self.device, 'screenshot_interval_set'):
            self.device.screenshot_interval_set(0.1)
        min_orb_dist = math.inf
        try:
            for pass_idx, (goal_xy, v_pulse_s) in enumerate(pass_plan, start=1):
                if v_pulse_s < -0.15:
                    logger.info(f'Archway astraxiom at {stop}: pass #{pass_idx} descending {-v_pulse_s:.2f}s')
                    _hold_fly_vertical(True, -v_pulse_s)
                elif v_pulse_s > 0.15:
                    logger.info(f'Archway astraxiom at {stop}: pass #{pass_idx} climbing {v_pulse_s:.2f}s')
                    _hold_fly_vertical(False, v_pulse_s)
                ctrl = GotoController(
                    Waypoint(goal_xy, threshold=1.8, speed='walk'),
                    end=False,
                    camera=getattr(self, 'map_camera', None),
                    motion=FlyMotion,
                )
                pass_t = Timer(8.5, count=6).start()
                for _ in self.loop(timeout=10.0):
                    if not (hasattr(self, 'is_flying') and self.is_flying()):
                        break
                    now_p = time.time()
                    res_mm = self.minimap.update(self.device.image, now=now_p, rotation=False)
                    pos = res_mm.position
                    if pos is not None:
                        min_orb_dist = min(min_orb_dist, math.dist(pos, stop.position))
                        if math.dist(pos, goal_xy) <= 2.0:
                            break
                    ctrl.camera_hint(res_mm.camera)
                    cmd = ctrl.step(pos, now_p, age=0.0, local=res_mm.local)
                    if joystick is not None and cmd.action == 'steer':
                        joystick.camera = cmd.camera
                        joystick.steer(cmd.bearing, run=False)
                    if pass_t.reached():
                        break
                if joystick is not None:
                    joystick.release()
                logger.info(f'Archway astraxiom pass #{pass_idx} to {goal_xy}: min_orb_dist={min_orb_dist:.2f}m')
        finally:
            if hasattr(self.device, 'screenshot_interval_set'):
                self.device.screenshot_interval_set()

        if hasattr(self, 'fly_land'):
            self.fly_land(dismount=True)
        if min_orb_dist <= 2.35:
            self.collected_counts['astraxiom'] += 1
            return DONE
        logger.warning(f'Archway astraxiom at {stop}: closest pass {min_orb_dist:.2f}m > 2.35m, marking FAILED')
        return FAILED

    def _chase_rail_astraxiom_hop(self, plane_id: int, hop_stop, prev_xyz: tuple[float, float, float]) -> bool:
        """
        Navigate locally (`allow_teleport=False` so `EntityResetOnPlayerLeaveRange` 100m never resets the rail)
        from `prev_xyz` to the next rail control point `hop_stop` after waiting briefly for the orb to depart.
        """
        is_live = hasattr(getattr(self, 'device', None), 'stuck_record_add')
        hop_h = float(hop_stop.target.height) if getattr(hop_stop, 'target', None) else None
        dist_3d = math.sqrt(
            (hop_stop.position[0] - prev_xyz[0]) ** 2
            + ((hop_h or prev_xyz[1]) - prev_xyz[1]) ** 2
            + (hop_stop.position[1] - prev_xyz[2]) ** 2
        )
        # Wait briefly for `RailTrigger` departure (~1.1s) before chasing, then let travel time cover rail transit.
        prev_detour = getattr(self, 'chest_detour', False)
        self.chest_detour = True
        try:
            if is_live:
                dep_t = Timer(1.1, count=2).start()
                for _ in self.loop():
                    if dep_t.reached():
                        break
                    self.ui_additional()
            arrived = False
            if hasattr(self, 'world_goto'):
                try:
                    arrived = bool(
                        self.world_goto(
                            plane_id,
                            hop_stop.position,
                            threshold=1.15,
                            height=hop_h,
                            allow_teleport=False,
                        )
                    )
                except TypeError:
                    arrived = bool(self.world_goto(plane_id, hop_stop.position, threshold=1.15, height=hop_h))
            here_hop = getattr(getattr(self, 'minimap', None), 'position', None)
            cur_h = getattr(self, 'nav_height', None)
            above_hop = self._target_above_ground(hop_stop)
            floor_hop = (hop_h - above_hop) if hop_h is not None else None
            need_hop_climb = (
                not arrived
                or (here_hop is not None and math.dist(here_hop, hop_stop.position) > 2.4)
                or (
                    cur_h is not None
                    and floor_hop is not None
                    and float(cur_h) < floor_hop - 2.6
                )
            )
            if (
                need_hop_climb
                and self._has_nav_context()
                and hasattr(self, 'nav_fly_allowed')
                and self.nav_fly_allowed()
                and hasattr(self, '_climb_to_upper_platform')
            ):
                # If still standing inside a covered ruin/cave (`5400022` stop 0 under y=171.4m roof), walk out to its
                # open-air lip first so `fly_takeoff` is unobstructed!
                here_now = getattr(getattr(self, 'minimap', None), 'position', None)
                h_now = getattr(self, 'nav_height', None)
                if (
                    here_now is not None
                    and h_now is not None
                    and hasattr(self, 'nav_has_roof_above')
                    and self.nav_has_roof_above(plane_id, here_now, h_now)
                    and hasattr(self, 'world_open_air_lip')
                ):
                    lip = self.world_open_air_lip(plane_id, here_now, h_now, radius=1.8)
                    if lip is not None and hasattr(self, 'goto_no_chest_detour'):
                        from tasks.map.control.waypoint import Waypoint
                        lip_pt, lip_y, _ = lip
                        logger.info(
                            f'Rail astraxiom chase: stepping out from roof to open-air lip '
                            f'({lip_pt[0]:.1f}, {lip_pt[1]:.1f}, y={lip_y:.1f}m) before flight'
                        )
                        self.goto_no_chest_detour(
                            Waypoint(lip_pt, threshold=1.8, speed='run', height=lip_y, timeout=10.0)
                        )
                arrived = bool(self._climb_to_upper_platform(hop_stop, threshold=1.15))
            # Ensure the rail orb (~7-8 m/s) has arrived at `hop_stop` if our flight shortcut got there faster!
            if is_live and dist_3d > 12.0:
                eta_s = min(max(dist_3d / 8.0 - 2.5, 0.8), 4.0)
                orb_t = Timer(eta_s, count=2).start()
                for _ in self.loop():
                    if orb_t.reached():
                        break
                    self.ui_additional()
            here_end = getattr(getattr(self, 'minimap', None), 'position', None)
            return arrived or (here_end is not None and math.dist(here_end, hop_stop.position) <= 2.6)
        finally:
            self.chest_detour = prev_detour

    def collect_astraxiom(self, stop) -> str:
        """
        Collect a 星律 (`astraxiom`, spawner 8001700, proximity interact 10040 at 1.5 m).
        For rail-moving 星律 (`ast_astraxiom_rail_move.asset`, 11 orbs across 新芽山谷 & 弗利斯城邦),
        triggers `stop_points[0]` and chases each rail stop locally without teleporting until pickup at
        `stop_points[-1]`.
        """
        target = getattr(stop, 'target', None)
        plane_id = int(
            (getattr(target, 'plane', 0) if target is not None else 0)
            or getattr(getattr(self, 'minimap', None), 'plane', 0)
            or 0
        )
        obj_id = int(getattr(target, 'object_id', 0) or 0) if target is not None else 0
        arch_spec = self.ARCHWAY_FLY_ASTRAXIOMS.get((plane_id, obj_id))
        if arch_spec is not None and self._has_nav_context():
            return self._collect_archway_astraxiom(stop, arch_spec)
        rail_pts = self.ASTRAXIOM_RAIL_STOPS.get((plane_id, obj_id))
        if not rail_pts or len(rail_pts) <= 1 or not self._has_nav_context():
            return self._collect_single_astraxiom_point(stop)

        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget

        logger.info(
            f'Astraxiom at {stop}: rail-moving orb ({plane_id}:{obj_id}) with {len(rail_pts)} stops -> '
            f'triggering & chasing locally'
        )
        first_res = self._collect_single_astraxiom_point(stop, count_collect=False, is_rail_point=True)
        if first_res != DONE:
            return first_res
        reg_id = int(getattr(target, 'region', 0) or 0) if target is not None else 0
        sp_id = int(getattr(target, 'spawner_id', 8001700) or 8001700) if target is not None else 8001700
        for hop_i, (wx, wy, wz) in enumerate(rail_pts[1:], start=1):
            hop_tgt = RouteTarget(
                (float(wx), float(wz)),
                'astraxiom',
                obj_id,
                sp_id,
                plane_id,
                height=float(wy),
                region=reg_id,
            )
            hop_stop = RouteStop(position=(float(wx), float(wz)), kind='astraxiom', target=hop_tgt)
            logger.info(
                f'Astraxiom rail ({plane_id}:{obj_id}) hop {hop_i}/{len(rail_pts) - 1}: '
                f'chasing to ({wx:.1f}, {wz:.1f}, y={wy:.1f}m)'
            )
            if not self._chase_rail_astraxiom_hop(plane_id, hop_stop, rail_pts[hop_i - 1]):
                logger.warning(
                    f'Astraxiom rail ({plane_id}:{obj_id}) hop {hop_i}/{len(rail_pts) - 1}: '
                    f'failed to reach ({wx:.1f}, {wz:.1f}, y={wy:.1f}m), FAILED'
                )
                return FAILED
            is_final = hop_i == len(rail_pts) - 1
            hop_res = self._collect_single_astraxiom_point(hop_stop, count_collect=is_final, is_rail_point=True)
            if hop_res != DONE:
                return hop_res
        return DONE

    def _collect_single_astraxiom_point(
        self,
        stop,
        count_collect: bool = True,
        is_rail_point: bool = False,
    ) -> str:
        """
        Collect or trigger a single 星律 (`astraxiom`, spawner 8001700, proximity interact 10040 at 1.5 m)
        coordinate, including tight pre-takeoff horizontal centering (`<= 0.55m` for floating orbs),
        upper-canopy over-landing recovery, and vertical fly-sweep through `target.height`.
        """
        logger.info(f'Collect astraxiom at {stop}')
        above_m = self._target_above_ground(stop)
        sweep_gate = 0.65 if is_rail_point else 1.5
        # 星律 auto-collects via proximity interact 10040 (range 1.5 m): center tightly (`<= 0.55m`) beneath
        # floating/rail orbs so vertical fly-sweep passes straight through the trigger sphere rather than grazing it.
        center_gate = 0.55 if above_m > sweep_gate else 1.2
        center_th = 0.50 if above_m > sweep_gate else 1.0
        can_live_goto = (
            hasattr(getattr(self, 'device', None), 'screenshot_interval_set')
            or 'goto' in getattr(self, '__dict__', {})
            or 'goto_no_chest_detour' in getattr(self, '__dict__', {})
        )
        if self.is_in_main() and can_live_goto:
            here = getattr(getattr(self, 'minimap', None), 'position', None)
            if here is not None and center_gate < math.dist(here, stop.position) <= 4.5 and hasattr(self, 'goto'):
                from tasks.map.control.waypoint import Waypoint
                logger.info(
                    f'Astraxiom at {stop}: nudging {math.dist(here, stop.position):.1f}m into '
                    f'{center_th:.2f}m pickup axis'
                )
                self.goto_no_chest_detour(Waypoint(tuple(stop.position), threshold=center_th, speed='walk',
                                                   blocked_threshold=1.8, timeout=6.0))
        has_lower = self._target_has_lower_ground(stop)
        target = getattr(stop, 'target', None)
        stop_h = float(target.height) if (target is not None and getattr(target, 'height', None)) else None
        if is_rail_point and stop_h is not None and self._has_nav_context() and hasattr(self, 'nav_walk'):
            here_rail = getattr(getattr(self, 'minimap', None), 'position', None)
            plane_rail = (
                getattr(target, 'plane', None)
                or getattr(getattr(self, 'minimap', None), 'plane', None)
            )
            walk_rail = self.nav_walk(plane_rail) if plane_rail else None
            mesh_rail = getattr(walk_rail, 'mesh', None) if walk_rail is not None else None
            if mesh_rail is not None and here_rail is not None and math.dist(here_rail, stop.position) <= 2.6:
                here_ys = [
                    float(mesh_rail.height(tr, here_rail))
                    for tr in mesh_rail.candidates(here_rail, radius=0.6)
                    if mesh_rail.contains(tr, here_rail) and float(mesh_rail.height(tr, here_rail)) <= stop_h + 1.5
                ]
                if here_ys:
                    above_m = max(above_m, stop_h - max(here_ys))
        climbed_canopy = False
        climbed_ok = False
        need_upper_climb = False
        swept_orb = False
        if (
            (above_m > sweep_gate or has_lower)
            and self.is_in_main()
            and hasattr(self, 'nav_fly_allowed')
            and self.nav_fly_allowed()
        ):
            if above_m > sweep_gate and hasattr(self, 'fly_takeoff'):
                # If an upper NavMesh layer also exists below a floating orb (e.g. `丰饶谷地 2500054` floating
                # +1.6m above a +115m belltower spire, `狼嚎平原 5400022` +3.2m above a +14m cliff, or `雾叶密林`
                # `(-360.5, 9.8)` +14.8m above a +32m branch), climb onto that upper platform before sweeping!
                cur_h = getattr(self, 'nav_height', None)
                here_pre_climb = getattr(getattr(self, 'minimap', None), 'position', None)
                plane_pre = (
                    getattr(target, 'plane', None)
                    or getattr(getattr(self, 'minimap', None), 'plane', None)
                )
                walk_pre = (
                    self.nav_walk(plane_pre)
                    if (plane_pre and self._has_nav_context() and hasattr(self, 'nav_walk'))
                    else None
                )
                mesh_pre = getattr(walk_pre, 'mesh', None) if walk_pre is not None else None
                # If already standing within <=1.6m horizontally under the orb with clear vertical sky (no NavMesh
                # deck/branch/cliff polygon containing `stop.position` above `cur_h + 2.5m`, e.g. `狼嚎平原 400271`
                # floating at y=114.9m next to a y=112.5m wall while standing on y=104.8m ground 0.9m underneath),
                # climb straight up through the orb instead of flying away onto the side cliff!
                clear_vertical_column = (
                    here_pre_climb is not None
                    and math.dist(here_pre_climb, stop.position) <= 1.6
                    and mesh_pre is not None
                    and stop_h is not None
                    and cur_h is not None
                    and not any(
                        float(cur_h) + 2.5 < float(mesh_pre.height(tr, stop.position)) <= stop_h + 1.5
                        for tr in mesh_pre.candidates(stop.position, radius=1.2)
                        if mesh_pre.contains(tr, stop.position)
                    )
                )
                floor_y_pre = (stop_h - above_m) if stop_h is not None else None
                below_branch_floor = (
                    above_m > 12.0
                    and cur_h is not None
                    and floor_y_pre is not None
                    and float(cur_h) < floor_y_pre - 4.5
                )
                need_upper_climb = (
                    not clear_vertical_column
                    and (
                        below_branch_floor
                        or (self._has_upper_platform_surface(stop) and not self._is_already_on_upper_plateau(stop))
                    )
                )
                if has_lower and self._has_nav_context() and hasattr(self, '_goto_fly') and need_upper_climb:
                    climbed_canopy = True
                    climbed_ok = bool(self._climb_to_upper_platform(stop, threshold=1.2))
                    cur_h = getattr(self, 'nav_height', None)
                eff_above = above_m
                if stop_h is not None and cur_h is not None and self._has_nav_context():
                    if float(cur_h) > stop_h + 3.5:
                        # Landed on an upper canopy/roof above `stop_h` (e.g. `迷迹森林 400774` at y=286.1m beneath
                        # y=301.9m upper tree branches): climb/drop specifically to `stop_h` rather than climbing UP
                        # away from the orb below!
                        logger.info(
                            f'Astraxiom at {stop}: standing on upper canopy above orb (y={float(cur_h):.1f}m > '
                            f'target_y={stop_h:.1f}m), re-landing onto orb layer'
                        )
                        if hasattr(self, '_climb_to_upper_platform') and self._climb_to_upper_platform(
                            stop, threshold=1.1
                        ):
                            climbed_ok = True
                            cur_h = getattr(self, 'nav_height', None)
                        if cur_h is not None and float(cur_h) > stop_h + 3.5:
                            logger.warning(
                                f'Astraxiom at {stop}: still on upper roof (y={float(cur_h):.1f}m > '
                                f'target_y={stop_h:.1f}m), refusing false DONE -> FAILED'
                            )
                            return FAILED
                    floor_y = stop_h - above_m
                    if not climbed_ok and float(cur_h) < floor_y - 4.5:
                        here_now = getattr(getattr(self, 'minimap', None), 'position', None) or stop.position
                        plane_now = (
                            getattr(target, 'plane', None)
                            or getattr(getattr(self, 'minimap', None), 'plane', None)
                        )
                        walk_now = self.nav_walk(plane_now) if (plane_now and hasattr(self, 'nav_walk')) else None
                        mesh_now = getattr(walk_now, 'mesh', None) if walk_now is not None else None
                        ceiling_between = False
                        if mesh_now is not None:
                            ceiling_between = any(
                                float(cur_h) + 3.5 < float(mesh_now.height(tr, here_now)) <= stop_h + 1.5
                                for tr in mesh_now.candidates(here_now, radius=1.6)
                                if mesh_now.contains(tr, here_now)
                            )
                        if ceiling_between or (floor_y - float(cur_h) > 12.0):
                            # Player fell into a lower ravine beneath a solid bridge/cavern (e.g. `迹影崖谷 3600772`
                            # at y=177.3m above y=165.4m bridge while standing in y=140.2m ravine): refuse false DONE!
                            logger.warning(
                                f'Astraxiom at {stop}: standing on wrong lower layer (y={float(cur_h):.1f}m vs '
                                f'floor_y={floor_y:.1f}m, target_y={stop_h:.1f}m), FAILED'
                            )
                            return FAILED
                    eff_above = max(above_m, stop_h - float(cur_h))
                here_pre_sweep = getattr(getattr(self, 'minimap', None), 'position', None)
                climb_s = min(max((eff_above + 3.0) / 3.8, 1.2), 24.0)
                logger.info(
                    f'Astraxiom at {stop}: floating +{eff_above:.1f}m above current floor, '
                    f'vertical fly-sweep ({climb_s:.1f}s)'
                )
                if self.fly_takeoff(climb_s=climb_s):
                    if not self._has_nav_context() and here_pre_sweep is None:
                        swept_orb = True
                    elif (
                        here_pre_sweep is not None
                        and math.dist(here_pre_sweep, stop.position) <= 0.65
                        and (not need_upper_climb or climbed_ok or eff_above <= above_m + 1.5)
                    ):
                        swept_orb = True
                    else:
                        here_air = getattr(getattr(self, 'minimap', None), 'position', None)
                        d_air = math.dist(here_air, stop.position) if here_air is not None else math.inf
                        can_joy_hold = (
                            'joystick' in getattr(self, '__dict__', {})
                            or hasattr(getattr(self, 'device', None), 'touch_send')
                            or hasattr(getattr(self, 'device', None), 'maatouch_send')
                        )
                        if (
                            0.45 < d_air <= 8.5
                            and can_joy_hold
                            and (not need_upper_climb or climbed_ok or eff_above <= above_m + 1.5)
                        ):
                            # Hover-glide horizontally at orb altitude over a 1.5-8.5m rock/canopy base instead of
                            # invoking `_goto_fly` (which re-climbs above the orb and orbits narrow perches).
                            if hasattr(self.minimap, 'update') and hasattr(self.device, 'screenshot'):
                                mm_air = self.minimap.update(self.device.screenshot())
                                if mm_air.camera is not None:
                                    self.joystick.camera = mm_air.camera
                            dx_a = float(stop.position[0] - here_air[0])
                            dz_a = float(stop.position[1] - here_air[1])
                            brg_a = math.degrees(math.atan2(dx_a, dz_a)) % 360.0
                            hold_s = min(max(d_air / 4.9, 0.28), 1.75)
                            logger.info(
                                f'Astraxiom at {stop}: hover-gliding {d_air:.1f}m ({brg_a:.0f} deg, {hold_s:.2f}s) '
                                f'over perch at orb altitude'
                            )
                            with self.joystick:
                                self.joystick.hold(brg_a, hold_s, run=False)
                            swept_orb = True
                        elif (
                            self._has_nav_context()
                            and hasattr(self, '_goto_fly')
                            and here_air is not None
                            and d_air > 0.9
                        ):
                            from tasks.map.control.waypoint import Waypoint
                            fly_r = self._goto_fly(Waypoint(tuple(stop.position), threshold=1.2, height=stop_h),
                                                   end=True)
                            here_post_fly = getattr(getattr(self, 'minimap', None), 'position', None)
                            if fly_r == ['arrive'] or (
                                here_post_fly is not None and math.dist(here_post_fly, stop.position) <= 1.35
                            ):
                                swept_orb = True
                        elif d_air <= 1.35:
                            swept_orb = True
                    self.device.screenshot()
                    if not self.is_in_main():
                        if not self.close_overlay_to_main(
                            timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=self.ASTRAXIOM_SETTLE
                        ):
                            return FAILED
                    if hasattr(self, 'fly_land'):
                        self.fly_land(dismount=True, quick=True, drop_height=eff_above + 1.5)
            elif has_lower and self._has_nav_context() and hasattr(self, '_goto_fly'):
                cur_h = getattr(self, 'nav_height', None)
                if stop_h is not None and (cur_h is None or float(cur_h) < stop_h - 3.0):
                    climbed_canopy = True
                    logger.info(
                        f'Astraxiom at {stop}: multi-layer canopy/bridge target (h={stop_h:.1f}m), '
                        f'climbing to upper platform'
                    )
                    if not self._climb_to_upper_platform(stop, threshold=1.2):
                        logger.warning(f'Astraxiom at {stop}: upper-platform climb missed, FAILED')
                        return FAILED
                    climbed_ok = True
        if (
            (above_m > 2.2 or (need_upper_climb and has_lower))
            and self._has_nav_context()
            and hasattr(self, 'nav_fly_allowed')
            and self.nav_fly_allowed()
            and not swept_orb
            and not (climbed_canopy and climbed_ok and above_m <= 2.2)
        ):
            logger.warning(
                f'Astraxiom at {stop}: aerial sweep / upper-platform climb did not intersect orb '
                f'(above_m={above_m:.1f}m, climbed_ok={climbed_ok}), refusing false DONE -> FAILED'
            )
            return FAILED
        if climbed_canopy and not swept_orb:
            here_end = getattr(getattr(self, 'minimap', None), 'position', None)
            if here_end is not None and math.dist(here_end, stop.position) > 3.5:
                logger.warning(
                    f'Astraxiom at {stop}: ended {math.dist(here_end, stop.position):.1f}m away (>3.5m), FAILED'
                )
                return FAILED
        wait_timer = Timer(self.ASTRAXIOM_WAIT, count=2).start()
        for _ in self.loop():
            if not self.is_in_main():
                if not self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=self.ASTRAXIOM_SETTLE):
                    return FAILED
                if count_collect:
                    self.collected_counts['astraxiom'] += 1
                return DONE

            if self.interact_row(ASTRAXIOM_INTERACTIONS) is not None:
                ok = self.interact_until_gone(
                    ASTRAXIOM_INTERACTIONS,
                    wait=self.ASTRAXIOM_WAIT,
                    taps=self.COLLECT_TAPS,
                    retap=self.COLLECT_RETAP,
                    settle=self.ASTRAXIOM_SETTLE,
                )
                self.device.screenshot()
                if not self.is_in_main():
                    if not self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=self.ASTRAXIOM_SETTLE):
                        return FAILED
                if ok or self.interact_row(ASTRAXIOM_INTERACTIONS) is None:
                    if count_collect:
                        self.collected_counts['astraxiom'] += 1
                    return DONE
                logger.warning(f'Astraxiom at {stop}: interaction row stays')
                return FAILED

            if wait_timer.reached():
                if count_collect:
                    self.collected_counts['astraxiom'] += 1
                return DONE
        return DONE

    def _nudge_goto(self, waypoint, stop=None):
        """
        Short precision walk onto an interactable without detouring to nearby HUD chests.
        Uses direct `_goto(..., end=True)` when available so a 1-3 m precision step never triggers
        30 s of multi-via-point cross-country replans, while preserving a `>= 0.75 m` cliff-lip margin
        whenever `stop` sits above lower ground.
        """
        prev_detour = getattr(self, 'chest_detour', False)
        self.chest_detour = True
        try:
            req = waypoint.get_threshold(True)
            has_drop = stop is not None and self._target_has_lower_ground(stop)
            eff_req = max(req, 0.75) if has_drop else req
            if hasattr(self, '_goto'):
                from tasks.map.control.waypoint import Waypoint
                step_wp = Waypoint(
                    waypoint.position,
                    threshold=eff_req,
                    speed='walk',
                    timeout=min(float(getattr(waypoint, 'timeout', 6.0) or 6.0), 9.5),
                    precise=getattr(waypoint, 'precise', False),
                )
                return self._goto(step_wp, end=True)
            return self.goto(waypoint)
        finally:
            self.chest_detour = prev_detour

    def _settle_wumi_after_tap(self, is_live: bool, tap_elapsed: float = 0.0) -> bool:
        """
        Wait out the 4.5s `ast_level_puzzle_umi.asset` farewell timeline (`Node 17: Wait(4.5)` ->
        `Node 21: ResultRewardUpload` + `Node 22: SetPuzzleState(4)`) before allowing bigmap/teleport
        to unload the scene, while dismissing any first-time guide/reward popup via screenshot loop.
        """
        if is_live:
            remain = max(0.2, float(self.WUMI_POST_TAP_SETTLE) - max(0.0, float(tap_elapsed)))
            wait_upload = Timer(remain, count=3).start()
            for _ in self.loop():
                if wait_upload.reached():
                    break
                if self.ui_additional():
                    continue
                self.handle_popup_cancel()
        else:
            self.device.screenshot()
        if not self.is_in_main():
            return self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=self.WUMI_SETTLE)
        return True

    def collect_wumi(self, stop) -> str:
        """
        Collect a 乌咪 (`wumi`, spawner 6021230, blueprint 300037).
        Checks matching `WUMI_INTERACTIONS` rows (调查 / 抚摸 / 查看 / 与{0}互动) and taps until gone,
        waiting out the 4.5s `ast_level_puzzle_umi` upload window (`WUMI_POST_TAP_SETTLE`) and handling
        follow-up dialogs or reward popups via `ui_additional()` / `close_overlay_to_main()`.
        If no row appears (proximity trigger 1006 fired on approach or already discovered before), settles cleanly.
        """
        import time as _time

        logger.info(f'Collect wumi at {stop}')
        if hasattr(self, 'ensure_on_foot'):
            self.ensure_on_foot()
        is_live = hasattr(getattr(self, 'device', None), 'stuck_record_add')
        if is_live:
            decel = Timer(0.30, count=1).start()
            while not decel.reached():
                self.device.screenshot()
        if not self.is_in_main():
            if not self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=self.WUMI_SETTLE):
                return FAILED
            self.collected_counts['wumi'] += 1
            return DONE
        if (
            self._minimap_stop_icon_state(stop) is False
            and not self._is_standing_on_overhead_roof(stop)
            and self.interact_row(WUMI_INTERACTIONS) is None
        ):
            here_w = getattr(getattr(self, 'minimap', None), 'position', None)
            if here_w is None or math.dist(here_w, stop.position) <= 4.5:
                logger.info(
                    f'Wumi at {stop}: minimap radar confirmed no unfinished icon on approach (already collected)'
                )
                self.collected_counts['wumi'] += 1
                return DONE

        wumi_wait_s = max(self.WUMI_ROW_WAIT, 4.2) if is_live else self.WUMI_ROW_WAIT
        t0 = _time.monotonic()
        tapped = self.interact_until_gone(
            WUMI_INTERACTIONS,
            wait=wumi_wait_s,
            taps=self.WUMI_TAPS,
            retap=self.WUMI_RETAP,
            settle=self.WUMI_SETTLE,
        )
        if tapped:
            if not self._settle_wumi_after_tap(is_live, tap_elapsed=_time.monotonic() - t0):
                return FAILED
            self.collected_counts['wumi'] += 1
            return DONE
        self.device.screenshot()
        if not self.is_in_main():
            if not self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=self.WUMI_SETTLE):
                return FAILED
        if self.interact_row(WUMI_INTERACTIONS) is not None:
            logger.warning(f'Wumi at {stop}: interaction row stays')
            return FAILED
        # `world_interact 2/3` (`调查`) has `battleInteract = 0`: nearby aggroed mobs hide the prompt until cleared.
        if (
            (is_live or getattr(self, '_force_puzzle_aggro_check', False))
            and hasattr(self, 'field_fight')
            and self.is_in_main()
            and self._is_puzzle_in_battle()
        ):
            if hasattr(self, 'field_special_kibo') and self.field_special_kibo() is not None:
                logger.warning(f'Wumi at {stop}: special/shiny kibo nearby, zero-attack SKIP')
                return SKIP
            logger.info(f'Wumi at {stop}: clearing aggroed nearby mob suppressing 调查 prompt')
            if self.field_fight(timeout=45, provoke=False, shiny_action='abort') == 'unproven':
                return SKIP
            if hasattr(self, 'ensure_on_foot'):
                self.ensure_on_foot()
            here_af = getattr(getattr(self, 'minimap', None), 'position', None)
            if here_af is not None and 0.9 < math.dist(here_af, stop.position) <= 8.0 and hasattr(self, 'goto'):
                from tasks.map.control.waypoint import Waypoint
                self._nudge_goto(Waypoint(tuple(stop.position), threshold=0.9, speed='walk', timeout=7.0), stop=stop)
            t0 = _time.monotonic()
            if self.interact_until_gone(
                WUMI_INTERACTIONS, wait=wumi_wait_s, taps=self.WUMI_TAPS,
                retap=self.WUMI_RETAP, settle=self.WUMI_SETTLE,
            ):
                if not self._settle_wumi_after_tap(is_live, tap_elapsed=_time.monotonic() - t0):
                    return FAILED
                self.collected_counts['wumi'] += 1
                return DONE
        # Nudge closer or turn into `WorldInteraction_2/3` (`调查`, `interactHeroAngle = 0#225`) forward cone!
        can_joy_w = (
            'joystick' in getattr(self, '__dict__', {})
            or hasattr(getattr(self, 'device', None), 'touch_send')
            or hasattr(getattr(self, 'device', None), 'maatouch_send')
        )
        here = getattr(getattr(self, 'minimap', None), 'position', None)
        if here is not None and 1.1 < math.dist(here, stop.position) <= 4.5 and hasattr(self, 'goto'):
            from tasks.map.control.waypoint import Waypoint
            logger.info(f'Wumi at {stop}: no row yet, nudging {math.dist(here, stop.position):.1f}m closer')
            self._nudge_goto(Waypoint(tuple(stop.position), threshold=0.9, speed='walk', timeout=6.0), stop=stop)
            t0 = _time.monotonic()
            if self.interact_until_gone(WUMI_INTERACTIONS, wait=2.5 if is_live else 1.5, taps=self.WUMI_TAPS,
                                        retap=self.WUMI_RETAP, settle=self.WUMI_SETTLE):
                self._settle_wumi_after_tap(is_live, tap_elapsed=_time.monotonic() - t0)
                self.collected_counts['wumi'] += 1
                return DONE
            here = getattr(getattr(self, 'minimap', None), 'position', here)
        if is_live and can_joy_w and here is not None and 0.15 <= math.dist(here, stop.position) <= 2.4:
            if hasattr(self.minimap, 'update') and hasattr(self.device, 'screenshot'):
                mm_w = self.minimap.update(self.device.screenshot())
                if getattr(mm_w, 'position', None) is not None:
                    here = mm_w.position
                if getattr(mm_w, 'camera', None) is not None:
                    self.joystick.camera = mm_w.camera
            brg_w = math.degrees(
                math.atan2(float(stop.position[0] - here[0]), float(stop.position[1] - here[1]))
            ) % 360.0
            with self.joystick:
                self.joystick.hold(brg_w, 0.22, run=False)
            t0 = _time.monotonic()
            if self.interact_until_gone(
                WUMI_INTERACTIONS, wait=2.6, taps=self.WUMI_TAPS, retap=self.WUMI_RETAP, settle=self.WUMI_SETTLE
            ):
                if not self._settle_wumi_after_tap(is_live, tap_elapsed=_time.monotonic() - t0):
                    return FAILED
                self.collected_counts['wumi'] += 1
                return DONE
        above_m = self._target_above_ground(stop)
        need_wumi_climb = above_m > 1.8 or (
            self._target_has_lower_ground(stop) and not self._is_already_on_upper_plateau(stop)
        )
        if (
            need_wumi_climb
            and hasattr(self, 'nav_fly_allowed')
            and self.nav_fly_allowed()
            and hasattr(self, 'fly_takeoff')
        ):
            climb_s = min(max((max(above_m, 4.0) + 3.0) / 3.8, 1.5), 14.0)
            logger.info(f'Wumi at {stop}: elevated (+{above_m:.1f}m), hover-climbing {climb_s:.1f}s onto ledge')
            climbed_ok = False
            if hasattr(self, '_goto_fly'):
                has_up_mesh = self._has_upper_platform_surface(stop)
                climb_th = 0.85 if has_up_mesh else 0.65
                climbed_ok = self._climb_to_upper_platform(stop, threshold=climb_th)
                if hasattr(self, 'ensure_on_foot'):
                    self.ensure_on_foot()
            elif self.fly_takeoff(climb_s=climb_s) and hasattr(self, 'fly_land'):
                self.fly_land(dismount=True, quick=True, drop_height=1.0)
                climbed_ok = True
            t0 = _time.monotonic()
            if self.interact_until_gone(
                WUMI_INTERACTIONS, wait=wumi_wait_s, taps=self.WUMI_TAPS,
                retap=self.WUMI_RETAP, settle=self.WUMI_SETTLE,
            ):
                self._settle_wumi_after_tap(is_live, tap_elapsed=_time.monotonic() - t0)
                self.collected_counts['wumi'] += 1
                return DONE
            if (above_m > 1.8 or self._target_has_lower_ground(stop)) and not climbed_ok:
                logger.warning(f'Wumi at {stop}: elevated/spire (+{above_m:.1f}m) climb missed, FAILED')
                return FAILED
            after_climb = getattr(getattr(self, 'minimap', None), 'position', None)
            if after_climb is not None and math.dist(after_climb, stop.position) > 2.8:
                logger.warning(
                    f'Wumi at {stop}: elevated ledge ended {math.dist(after_climb, stop.position):.1f}m away '
                    f'(>2.8m) with no row, refusing false DONE -> FAILED'
                )
                return FAILED
        elif above_m > 3.2:
            logger.warning(
                f'Wumi at {stop}: elevated +{above_m:.1f}m above ground (>3.2m range) without flight climb, FAILED'
            )
            return FAILED
        here_end = getattr(getattr(self, 'minimap', None), 'position', None)
        if here_end is not None and math.dist(here_end, stop.position) > 3.2:
            if (
                not (above_m > 1.8 or self._target_has_lower_ground(stop))
                and hasattr(self, 'nav_fly_allowed')
                and self.nav_fly_allowed()
                and hasattr(self, 'fly_takeoff')
                and hasattr(self, '_goto_fly')
            ):
                from tasks.map.control.waypoint import Waypoint
                stop_h = (stop.target.height or None) if getattr(stop, 'target', None) is not None else None
                logger.info(
                    f'Wumi at {stop}: blocked {math.dist(here_end, stop.position):.1f}m away on foot, '
                    f'air-hopping over obstacle onto perch'
                )
                if self.fly_takeoff(climb_s=2.0):
                    self._goto_fly(Waypoint(tuple(stop.position), threshold=1.0, height=stop_h), end=True)
                    if hasattr(self, 'ensure_on_foot'):
                        self.ensure_on_foot()
                    t0 = _time.monotonic()
                    if self.interact_until_gone(
                        WUMI_INTERACTIONS, wait=wumi_wait_s, taps=self.WUMI_TAPS,
                        retap=self.WUMI_RETAP, settle=self.WUMI_SETTLE,
                    ):
                        self._settle_wumi_after_tap(is_live, tap_elapsed=_time.monotonic() - t0)
                        self.collected_counts['wumi'] += 1
                        return DONE
                    here_end = getattr(getattr(self, 'minimap', None), 'position', None)
            if here_end is not None and math.dist(here_end, stop.position) > 3.2:
                logger.warning(
                    f'Wumi at {stop}: ended {math.dist(here_end, stop.position):.1f}m away (>3.2m) with no row, FAILED'
                )
                return FAILED
        # Low-headroom covered hollow recovery (e.g. 雾叶密林 2610144 at (-697.1, -34.9, y=126.2) under a
        # y=131.5m cliff/tree-root arch): if approach landed on the overhead NE cliff, route around on 3D ground
        # to `world_pocket_entrance` (the SW hollow mouth at y=124.8m) and run+jump over the 1.3m root into `stop`.
        target = getattr(stop, 'target', None)
        stop_h = float(target.height) if (target is not None and getattr(target, 'height', None)) else None
        plane = getattr(target, 'plane', None) or getattr(getattr(self, 'minimap', None), 'plane', None)
        pocket_ent = (
            self.world_pocket_entrance(plane, stop.position, stop_h)
            if (
                stop_h is not None
                and bool(plane)
                and hasattr(self, 'world_pocket_entrance')
                and self._has_nav_context()
            )
            else None
        )
        if pocket_ent is not None and (hasattr(self, '_goto') or hasattr(self, 'goto')):
            from tasks.map.control.waypoint import Waypoint

            mouth_pt, mouth_y = pocket_ent
            logger.info(
                f'Wumi at {stop}: hollow pocket entrance at ({mouth_pt[0]:.1f}, {mouth_pt[1]:.1f}, y={mouth_y:.1f}m), '
                f'routing around trunk and running in on foot'
            )
            walk_w = self.nav_walk(plane) if hasattr(self, 'nav_walk') else None
            here_now = getattr(getattr(self, 'minimap', None), 'position', None)
            mouth_wps = [mouth_pt]
            if (
                walk_w is not None
                and here_now is not None
                and math.dist(here_now, mouth_pt) > 2.5
                and hasattr(walk_w, 'plan')
            ):
                planned_m = walk_w.plan(here_now, mouth_pt, radius=1.6, heights=(None, mouth_y))
                if getattr(planned_m, 'ok', False) and planned_m.points:
                    mouth_wps = list(planned_m.points)
                    if math.dist(mouth_wps[-1], mouth_pt) > 1.5:
                        mouth_wps.append(mouth_pt)
            step_fn = self._goto if hasattr(self, '_goto') else self.goto
            for idx_m, m_xy in enumerate(mouth_wps):
                is_last_m = idx_m == len(mouth_wps) - 1
                if hasattr(self, '_goto'):
                    step_fn(
                        Waypoint((float(m_xy[0]), float(m_xy[1])), threshold=1.5 if is_last_m else 2.4,
                                 speed='run', timeout=8.5, height=mouth_y if is_last_m else None),
                        end=is_last_m,
                    )
                else:
                    step_fn(Waypoint((float(m_xy[0]), float(m_xy[1])), threshold=1.5, speed='run', timeout=8.5))
            here_m = getattr(getattr(self, 'minimap', None), 'position', None)
            if (
                (here_m is not None and math.dist(here_m, mouth_pt) > 2.8 or self._is_standing_on_overhead_roof(stop))
                and hasattr(self, 'nav_fly_allowed')
                and self.nav_fly_allowed()
                and hasattr(self, 'fly_takeoff')
                and hasattr(self, '_goto_fly')
            ):
                logger.info(
                    f'Wumi at {stop}: air-dropping off overhead cliff to hollow mouth '
                    f'({mouth_pt[0]:.1f}, {mouth_pt[1]:.1f}, y={mouth_y:.1f}m)'
                )
                if self.fly_takeoff(climb_s=1.6):
                    self._goto_fly(Waypoint(mouth_pt, threshold=1.4, height=mouth_y), end=True)
                here_m = getattr(getattr(self, 'minimap', None), 'position', None)
            if hasattr(self, 'nav_height_set') and (here_m is None or math.dist(here_m, mouth_pt) <= 2.8):
                self.nav_height_set(mouth_y, here_m or mouth_pt)
            if hasattr(self, 'ensure_on_foot'):
                self.ensure_on_foot()
            if (
                (is_live or getattr(self, '_force_puzzle_aggro_check', False))
                and hasattr(self, 'field_fight')
                and self.is_in_main()
                and self._is_puzzle_in_battle()
            ):
                if hasattr(self, 'field_special_kibo') and self.field_special_kibo() is not None:
                    logger.warning(f'Wumi at {stop}: special/shiny kibo nearby at hollow mouth, zero-attack SKIP')
                    return SKIP
                logger.info(f'Wumi at {stop}: clearing aggroed forest mob at hollow mouth')
                if self.field_fight(timeout=45, provoke=False, shiny_action='abort') == 'unproven':
                    return SKIP
                if hasattr(self, 'ensure_on_foot'):
                    self.ensure_on_foot()
            def _face_wumi_inside_hollow():
                # `WorldInteraction_2/3` (`调查`) has `interactHeroAngle = 0#225` (±112.5° forward cone) and
                # `interactRange = 2.0m`: after vaulting onto the root shelf, turn forward toward `stop.position`
                # without stepping off into the center pit.
                here_f = getattr(getattr(self, 'minimap', None), 'position', None)
                if here_f is None or not hasattr(self, 'joystick'):
                    return
                d_f = math.dist(here_f, stop.position)
                if not (0.20 <= d_f <= 2.4):
                    return
                if hasattr(self.minimap, 'update') and hasattr(self.device, 'screenshot'):
                    mm_f = self.minimap.update(self.device.screenshot())
                    mm_pos = getattr(mm_f, 'position', None)
                    if mm_pos is not None:
                        here_f = mm_pos
                    mm_cam = getattr(mm_f, 'camera', None)
                    if mm_cam is not None:
                        self.joystick.camera = mm_cam
                brg_f = math.degrees(
                    math.atan2(float(stop.position[0] - here_f[0]), float(stop.position[1] - here_f[1]))
                ) % 360.0
                with self.joystick:
                    self.joystick.hold(brg_f, 0.18, run=False)

            tunnel_corridor = (
                self.world_pocket_corridor(plane, stop.position, stop_h)
                if hasattr(self, 'world_pocket_corridor')
                else None
            )
            if tunnel_corridor is not None:
                # Walk smoothly on foot (`speed='walk'`, zero stall-jump onto outer log bark) along the raycasted
                # 3D hollow-trunk / underground-cavern gallery straight to `stop.position`.
                for c_xy in tunnel_corridor[2]:
                    pt_c = (float(c_xy[0]), float(c_xy[1]))
                    if hasattr(self, '_goto'):
                        self._goto(
                            Waypoint(pt_c, threshold=1.2, speed='walk', blocked_threshold=2.0, timeout=10.0),
                            end=True,
                        )
                    else:
                        self.goto(Waypoint(pt_c, threshold=1.2, speed='walk', blocked_threshold=2.0, timeout=10.0))
                _face_wumi_inside_hollow()
                t0 = _time.monotonic()
                if self.interact_until_gone(
                    WUMI_INTERACTIONS, wait=2.2 if is_live else self.WUMI_ROW_WAIT, taps=self.WUMI_TAPS,
                    retap=self.WUMI_RETAP, settle=self.WUMI_SETTLE,
                ):
                    if not self._settle_wumi_after_tap(is_live, tap_elapsed=_time.monotonic() - t0):
                        return FAILED
                    self.collected_counts['wumi'] += 1
                    return DONE
                if hasattr(self, '_goto'):
                    self._goto(
                        Waypoint(tuple(stop.position), threshold=0.85, speed='walk', blocked_threshold=1.8,
                                 timeout=9.0, height=stop_h),
                        end=True,
                    )
                else:
                    self.goto(
                        Waypoint(tuple(stop.position), threshold=0.85, speed='walk', blocked_threshold=1.8, timeout=9.0)
                    )
                _face_wumi_inside_hollow()
            else:
                # Probe the y=125.5m root-rim shelf (`72%` from mouth_pt to stop) BEFORE stepping into `stop.position`
                rim_pt = (
                    float(mouth_pt[0] * 0.28 + stop.position[0] * 0.72),
                    float(mouth_pt[1] * 0.28 + stop.position[1] * 0.72),
                )
                if hasattr(self, '_goto'):
                    self._goto(
                        Waypoint(
                            rim_pt, threshold=0.80, speed='run', blocked_threshold=1.6, timeout=6.5, height=stop_h
                        ),
                        end=True,
                    )
                else:
                    self.goto(Waypoint(rim_pt, threshold=0.80, speed='run', blocked_threshold=1.6, timeout=6.5))
                _face_wumi_inside_hollow()
                t0 = _time.monotonic()
                if self.interact_until_gone(
                    WUMI_INTERACTIONS, wait=2.6 if is_live else self.WUMI_ROW_WAIT, taps=self.WUMI_TAPS,
                    retap=self.WUMI_RETAP, settle=self.WUMI_SETTLE,
                ):
                    if not self._settle_wumi_after_tap(is_live, tap_elapsed=_time.monotonic() - t0):
                        return FAILED
                    self.collected_counts['wumi'] += 1
                    return DONE
                if hasattr(self, '_goto'):
                    self._goto(
                        Waypoint(tuple(stop.position), threshold=0.9, speed='run', blocked_threshold=2.0,
                                 timeout=8.5, height=stop_h),
                        end=True,
                    )
                else:
                    self.goto(
                        Waypoint(tuple(stop.position), threshold=0.9, speed='run', blocked_threshold=2.0, timeout=8.5)
                    )
                _face_wumi_inside_hollow()
            t0 = _time.monotonic()
            if self.interact_until_gone(
                WUMI_INTERACTIONS, wait=wumi_wait_s, taps=self.WUMI_TAPS,
                retap=self.WUMI_RETAP, settle=self.WUMI_SETTLE,
            ):
                self._settle_wumi_after_tap(is_live, tap_elapsed=_time.monotonic() - t0)
                self.collected_counts['wumi'] += 1
                return DONE
            after_hollow = getattr(getattr(self, 'minimap', None), 'position', None)
            if after_hollow is not None and math.dist(after_hollow, stop.position) > 1.8:
                logger.warning(
                    f'Wumi at {stop}: hollow pocket entry ended {math.dist(after_hollow, stop.position):.1f}m away '
                    f'(>1.8m) with no row, refusing false DONE -> FAILED'
                )
                return FAILED
        if self._is_standing_on_overhead_roof(stop):
            logger.warning(f'Wumi at {stop}: standing on overhead roof/cliff above target with no row, FAILED')
            return FAILED
        if self._minimap_stop_icon_state(stop) is True:
            # Minimap radar proved the Wumi is right here (`<= 4.5m`), e.g. `迷迹森林 400308 (-9.0, 229.7)` behind a
            # forest stump/crate: step 1.2m around the opposite side, face `stop.position`, and probe once more!
            here_r = getattr(getattr(self, 'minimap', None), 'position', None)
            if is_live and can_joy_w and here_r is not None and math.dist(here_r, stop.position) <= 3.5:
                opp_brg = math.degrees(
                    math.atan2(float(stop.position[0] - here_r[0]), float(stop.position[1] - here_r[1]))
                ) % 360.0
                for delta_deg in (90.0, 270.0):
                    if hasattr(self.minimap, 'update') and hasattr(self.device, 'screenshot'):
                        mm_r = self.minimap.update(self.device.screenshot())
                        if getattr(mm_r, 'camera', None) is not None:
                            self.joystick.camera = mm_r.camera
                    with self.joystick:
                        self.joystick.hold((opp_brg + delta_deg) % 360.0, 0.35, run=False)
                    if hasattr(self.minimap, 'update') and hasattr(self.device, 'screenshot'):
                        mm_r2 = self.minimap.update(self.device.screenshot())
                        p2 = getattr(mm_r2, 'position', None) or here_r
                        if getattr(mm_r2, 'camera', None) is not None:
                            self.joystick.camera = mm_r2.camera
                    else:
                        p2 = here_r
                    face_b = math.degrees(
                        math.atan2(float(stop.position[0] - p2[0]), float(stop.position[1] - p2[1]))
                    ) % 360.0
                    with self.joystick:
                        self.joystick.hold(face_b, 0.24, run=False)
                    t0 = _time.monotonic()
                    if self.interact_until_gone(
                        WUMI_INTERACTIONS, wait=2.6, taps=self.WUMI_TAPS,
                        retap=self.WUMI_RETAP, settle=self.WUMI_SETTLE,
                    ):
                        if not self._settle_wumi_after_tap(is_live, tap_elapsed=_time.monotonic() - t0):
                            return FAILED
                        self.collected_counts['wumi'] += 1
                        return DONE
            logger.warning(
                f'Wumi at {stop}: minimap radar confirmed unfinished wumi icon on approach, '
                f'but 0 interaction rows activated -> refusing false DONE -> FAILED'
            )
            return FAILED
        logger.info(f'Wumi at {stop}: no row, auto-triggered or collected before')
        self.collected_counts['wumi'] += 1
        return DONE

    def collect_readable(self, stop) -> str:
        """
        Read a world book/letter/tablet (`readable`, WorldInteraction 4150 / 10030 `阅读`).
        Taps the `阅读` / `调查` row, then closes the book reader overlay cleanly via close/back/ESC
        until `is_in_main()` settles, and returns `DONE`.
        """
        logger.info(f'Collect readable at {stop}')
        wait_timer = Timer(self.READABLE_ROW_WAIT, count=3).start()
        retap_timer = Timer(self.READABLE_RETAP)
        settle_timer = Timer(self.READABLE_SETTLE, count=2)
        tapped = 0
        opened_overlay = False
        nudged = False
        climbed_upper = False

        for _ in self.loop():
            if not self.is_in_main():
                opened_overlay = True
                break

            row = self.interact_row(READABLE_INTERACTIONS)
            if row is not None:
                settle_timer.clear()
                if tapped and not retap_timer.reached():
                    continue
                if tapped >= self.READABLE_TAPS:
                    logger.warning(f'Readable at {stop}: row stays after {tapped} taps')
                    return FAILED
                self.device.click(row)
                tapped += 1
                retap_timer.reset()
                continue

            if tapped:
                settle_timer.start()
                if settle_timer.reached():
                    break
                continue

            if wait_timer.reached():
                if not nudged and hasattr(self, 'goto'):
                    nudged = True
                    here = getattr(getattr(self, 'minimap', None), 'position', None)
                    if here is not None and 0.6 < math.dist(here, stop.position) <= 4.5:
                        from tasks.map.control.waypoint import Waypoint
                        logger.info(
                            f'Readable at {stop}: no 阅读 row yet, nudging '
                            f'{math.dist(here, stop.position):.1f}m closer to exact coordinate'
                        )
                        self._nudge_goto(Waypoint(stop.position, speed='walk', threshold=0.6, timeout=8.0))
                        wait_timer = Timer(2.0, count=2).start()
                        continue
                if (
                    not climbed_upper
                    and hasattr(getattr(self, 'config', None), 'config_name')
                    and (self._target_above_ground(stop) > 2.0 or self._target_has_lower_ground(stop))
                    and self._has_upper_platform_surface(stop)
                    and hasattr(self, 'nav_fly_allowed')
                    and self.nav_fly_allowed()
                    and hasattr(self, '_goto_fly')
                ):
                    climbed_upper = True
                    logger.info(f'Readable at {stop}: no 阅读 row on lower ground, climbing onto upper platform')
                    self._climb_to_upper_platform(stop, threshold=0.95)
                    if hasattr(self, 'ensure_on_foot'):
                        self.ensure_on_foot()
                    wait_timer = Timer(2.2, count=2).start()
                    continue
                logger.warning(f'Readable at {stop}: no 阅读 row found')
                return FAILED

        if opened_overlay or not self.is_in_main():
            if not self.close_overlay_to_main(
                timeout=self.BOOK_CLOSE_TIMEOUT,
                settle=self.READABLE_SETTLE,
                prefer_readable_close=True,
            ):
                logger.warning(f'Readable at {stop}: book reader overlay did not close')
                return FAILED

        self.collected_counts['readable'] += 1
        return DONE

    def collect_scenic(self, stop) -> str:
        """
        Trigger a Scenic Photo Point (`景观点`, exploreType=4, 10 EXP each, interactRange=1.0 m).
        Uses a pure screenshot-driven state machine (zero fixed sleeps): dismounts so the interact
        row stabilizes, taps `景观点` / `拍照点`, waits through camera fade-in, presses `SCENIC_SHUTTER`
        while the scenic viewfinder (`视角01` / shutter disc) is visible, and closes cleanly back to `page_main`.
        """
        logger.info(f'Collect scenic point at {stop}')
        if hasattr(self, 'ensure_on_foot'):
            self.ensure_on_foot()
        if hasattr(getattr(self, 'device', None), 'stuck_record_add'):
            decel = Timer(0.35, count=1).start()
            while not decel.reached():
                self.device.screenshot()
        # CloudWeb world interact rows take up to ~5.1s after aerial drop-land dismount to surface on HUD
        scenic_wait_s = (
            self.SCENIC_ROW_WAIT if hasattr(getattr(self, 'device', None), 'stuck_record_add') else self.WUMI_ROW_WAIT
        )
        wait_timer = Timer(scenic_wait_s, count=3).start()
        retap_timer = Timer(self.COLLECT_RETAP)
        # Camera fade-in after clicking `景观点` takes ~1.3-1.8s: keep polling >=2.5s before assuming no camera
        settle_timer = Timer(2.5, count=3)
        tapped = 0
        ever_saw_row = False
        opened_overlay = False
        nudged = False
        climbed = False
        climb_arrived = True
        retried_miss = False

        for _ in self.loop(timeout=75):
            if not self.is_in_main() or is_scenic_camera_shutter(self.device.image):
                opened_overlay = True
                break

            row = self.interact_row(SCENIC_INTERACTIONS)
            if row is not None:
                ever_saw_row = True
                settle_timer.clear()
                if tapped and not retap_timer.reached():
                    continue
                if tapped >= self.COLLECT_TAPS:
                    logger.warning(f'Scenic point at {stop}: interaction row stays after {tapped} taps')
                    return FAILED
                self.device.click(row)
                tapped += 1
                retap_timer.reset()
                continue

            if tapped:
                settle_timer.start()
                if settle_timer.reached():
                    if not retried_miss and hasattr(self, 'goto'):
                        # Residual walk momentum on CloudWeb may slide 0.1m past the 1.0m beam right at tap:
                        # step back squarely onto stop.position at walk speed and re-tap cleanly.
                        retried_miss = True
                        tapped = 0
                        settle_timer.clear()
                        from tasks.map.control.waypoint import Waypoint
                        logger.info(f'Scenic point at {stop}: tap did not open camera, re-centering onto beam')
                        self._nudge_goto(
                            Waypoint(tuple(stop.position), threshold=0.95, speed='walk', timeout=6.0), stop=stop
                        )
                        if hasattr(getattr(self, 'device', None), 'stuck_record_add'):
                            decel_re = Timer(0.5, count=2).start()
                            while not decel_re.reached():
                                self.device.screenshot()
                        wait_timer = Timer(2.5, count=3).start()
                        continue
                    break
                continue

            if wait_timer.reached():
                # 1. Nudge directly onto the exact scenic beam coordinate (1.0 m range) before retrying
                if not nudged and hasattr(self, 'goto'):
                    nudged = True
                    here = getattr(getattr(self, 'minimap', None), 'position', None)
                    if here is not None and (
                        0.65 < math.dist(here, stop.position) <= 4.5
                        or (
                            math.dist(here, stop.position) <= 18.0
                            and self._is_already_on_upper_plateau(stop, here=here)
                        )
                    ):
                        logger.info(f'Scenic point at {stop}: nudging {math.dist(here, stop.position):.1f}m closer')
                        self._walk_upper_plateau(stop, threshold=0.95, timeout=9.0)
                        if hasattr(getattr(self, 'device', None), 'stuck_record_add'):
                            decel_n = Timer(0.5, count=2).start()
                            while not decel_n.reached():
                                self.device.screenshot()
                        wait_timer = Timer(3.2, count=3).start()
                        continue
                # 2. Bridge / upper-platform scenic point (e.g. 丰饶谷地 400294 at y=210.1 over y=202.2 canal):
                #    if we landed underneath on lower ground, fly cleanly onto target.height.
                if (
                    not climbed
                    and not (
                        here is not None
                        and math.dist(here, stop.position) > 1.8
                        and self._is_already_on_upper_plateau(stop, here=here)
                    )
                    and (self._target_above_ground(stop) > 1.8 or self._target_has_lower_ground(stop))
                    and hasattr(self, 'nav_fly_allowed')
                    and self.nav_fly_allowed()
                    and hasattr(self, '_goto_fly')
                ):
                    climbed = True
                    nudged = False
                    logger.info(f'Scenic point at {stop}: no row on lower layer, climbing onto upper platform')
                    climb_tol = 1.0 if self._target_above_ground(stop) > 3.0 else 0.85
                    climb_arrived = self._climb_to_upper_platform(stop, threshold=climb_tol)
                    if hasattr(self, 'ensure_on_foot'):
                        self.ensure_on_foot()
                    if hasattr(getattr(self, 'device', None), 'stuck_record_add'):
                        decel2 = Timer(0.35, count=1).start()
                        while not decel2.reached():
                            self.device.screenshot()
                    wait_timer = Timer(scenic_wait_s, count=3).start()
                    continue
                break

        if opened_overlay or not self.is_in_main():
            # Tapping `景观点` opens the scenic camera viewfinder (`视角01` + shutter disc at (1170, 360)):
            # CloudWeb's camera intro pan takes ~3.5-6.0s before the viewfinder HUD fades in, so wait up to
            # 9s for `SCENIC_SHUTTER` / `视角` and NEVER credit `DONE` if no shutter shot was fired.
            shutter_taps = 0
            shutter_interval = Timer(2.4)
            cam_wait = Timer(9.0, count=8).start()
            post_shutter = Timer(2.4, count=3)
            for _ in self.loop(timeout=24):
                if self.is_in_main():
                    break
                is_cam = is_scenic_camera_shutter(self.device.image)
                if not is_cam:
                    view_txt = OCR_SCENIC_VIEW.ocr_single_line(self.device.image).replace(' ', '')
                    is_cam = has_word(view_txt, '视角')
                if is_cam:
                    cam_wait.reset()
                    if shutter_taps < 2 and (shutter_taps == 0 or shutter_interval.reached()):
                        shutter_taps += 1
                        logger.info(
                            f'Scenic point at {stop}: camera viewfinder active, '
                            f'pressing SCENIC_SHUTTER (#{shutter_taps})'
                        )
                        self.device.click(SCENIC_SHUTTER)
                        shutter_interval.reset()
                        post_shutter.reset()
                    elif shutter_taps >= 2 and post_shutter.reached():
                        break
                    continue
                if shutter_taps > 0:
                    post_shutter.start()
                    if post_shutter.reached():
                        break
                    continue
                if cam_wait.reached():
                    break
            if not self.is_in_main() and not self.close_overlay_to_main(
                timeout=max(self.BOOK_CLOSE_TIMEOUT, 20.0),
                settle=self.READABLE_SETTLE,
            ):
                logger.warning(f'Scenic point at {stop}: scenic overlay/cutscene did not return to page_main')
                return FAILED
            if shutter_taps <= 0:
                logger.warning(f'Scenic point at {stop}: scenic overlay closed with 0 shutter taps, marking FAILED')
                return FAILED
            self.collected_counts['scenic'] += 1
            return DONE

        if tapped or ever_saw_row:
            logger.warning(f'Scenic point at {stop}: saw/tapped row ({tapped}x) without camera shutter, FAILED')
            return FAILED
        if self.interact_row(SCENIC_INTERACTIONS) is None:
            here = getattr(getattr(self, 'minimap', None), 'position', None)
            if here is not None and math.dist(here, stop.position) > 1.15:
                logger.warning(
                    f'Scenic point at {stop}: no interaction row while still '
                    f'{math.dist(here, stop.position):.1f}m away (>1.0m beam), marking FAILED'
                )
                return FAILED
            if climbed and not climb_arrived:
                logger.warning(f'Scenic point at {stop}: upper-platform climb did not arrive cleanly, FAILED')
                return FAILED
            if self._target_above_ground(stop) > 3.0 and not climbed and hasattr(self, '_goto_fly'):
                logger.warning(f'Scenic point at {stop}: elevated spire target visited without climb, FAILED')
                return FAILED
            if self._target_has_lower_ground(stop):
                if (
                    not climbed
                    and hasattr(self, '_goto_fly')
                    and hasattr(self, 'nav_fly_allowed')
                    and self.nav_fly_allowed()
                ):
                    logger.warning(f'Scenic point at {stop}: cliff/bridge target visited without climb, FAILED')
                    return FAILED
                if here is not None and hasattr(self, 'config'):
                    # Under an overhanging cliff lip (`400305`, `400339`), 2D (x, z) matches BOTH the upper lip
                    # and the lower canyon base, so never assume "already collected -> DONE" without shutter
                    # whenever a lower NavMesh layer overlaps within 1.8 m (`reconcile_route_record` marks 100%
                    # sub-regions done directly from the official 探索度 panel).
                    target = getattr(stop, 'target', None)
                    stop_h = float(target.height) if (target is not None and getattr(target, 'height', None)) else None
                    plane = getattr(target, 'plane', None) or getattr(getattr(self, 'minimap', None), 'plane', None)
                    walk = self.nav_walk(plane) if (plane and hasattr(self, 'nav_walk')) else None
                    mesh = getattr(walk, 'mesh', None) if walk is not None else None
                    if mesh is not None and stop_h is not None:
                        near_here = [
                            float(mesh.height(tr, here))
                            for tr in mesh.candidates(here, radius=3.5)
                        ]
                        if any(y < stop_h - 3.0 for y in near_here):
                            logger.warning(
                                f'Scenic point at {stop}: {here} overlaps lower layer (<{stop_h - 3.0:.1f}m) '
                                f'with 0 shutter taps, refusing false DONE -> FAILED'
                            )
                            return FAILED
            logger.info(f'Scenic point at {stop}: no interaction row at target, already collected')
            return DONE
        logger.warning(f'Scenic point at {stop}: interaction row stays')
        return FAILED

    def collect_kibo_egg(self, stop) -> str:
        """
        Pick up a wild Kibo Egg (`神秘的蛋？？`, world_interact 30, interactRange=1.0 m).
        Supports both standard `WorldInteraction_30` rows and OCR fallback for `神秘的蛋` / `奇波蛋`.

        Returns:
            str: DONE if the egg showed, or a placed one was taken before; SKIP if nothing is there or nothing came
                of the tap; FAILED if the row stayed
        """
        logger.info(f'Collect wild kibo egg at {stop}')
        wait_timer = Timer(2.5, count=3).start()
        # The splash with the egg comes about 5 s after the tap
        reward = Timer(10, count=10)
        retap = Timer(2.5, count=2)
        tapped = 0
        looks = 0
        for _ in self.loop(timeout=30):
            if not self.is_in_main():
                self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=1.0)
                if not tapped:
                    continue
                self.collected_counts['kibo_egg'] += 1
                return DONE
            row = self.interact_row(EGG_INTERACTIONS)
            if row is None:
                for res in OCR_EGG_PROMPT.detect_and_ocr(self.device.image):
                    if any(name in res.ocr_text for name in ('神秘的蛋', '奇波蛋', '謎のタマゴ', 'キボのタマゴ')):
                        row = res.button
                        break
            if row is not None:
                # The row goes away within a second of a tap that took
                if tapped and not retap.reached():
                    continue
                if tapped >= self.COLLECT_TAPS:
                    logger.warning(f'KiboEgg at {stop}: prompt stays after {tapped} taps')
                    return FAILED
                self.device.click(row)
                tapped += 1
                retap.reset()
                reward.reset()
                continue
            if tapped:
                if reward.reached():
                    logger.warning(f'KiboEgg at {stop}: the row is gone, no egg seen, not counted')
                    return SKIP
                continue
            if wait_timer.reached():
                # Four nests of 12-07 to 12-09 were called empty and gave their egg later in the same cycle
                if looks < 2 and self.world_face_spot(
                        stop.position, step_off=looks > 0, height=stop.target.height if stop.target else 0.):
                    looks += 1
                    wait_timer.reset()
                    continue
                # Respawning egg nest (20/51 or 30/47 active per 3-day cycle) not spawned right now:
                # return SKIP so empty nests are not counted as picked eggs or put on a 70h cooldown.
                if stop.target is not None and stop.target.reborn:
                    logger.info(f'KiboEgg at {stop}: respawning nest empty right now, skipping')
                    return SKIP
                logger.info(f'KiboEgg at {stop}: static egg already collected before')
                return DONE
        return FAILED

    def _puzzle_grid_mode(self) -> str:
        """
        Puzzle Kibo Grid mode from `config.WorldExplore.PuzzleGrid`:
        - 'auto_setup': auto-fill all 9 elements via in-game 一键装配 once if needed, then cast by element
        - 'use_existing': use player's existing 9-slot grid without clicking 编辑网格
        - 'squad_only': only use the 3 active combat-squad Kibos (never open 9-slot grid)
        """
        cfg = getattr(getattr(self, 'config', None), 'WorldExplore', None)
        mode = getattr(cfg, 'PuzzleGrid', None)
        if mode in ('auto_setup', 'use_existing', 'squad_only'):
            return mode
        return 'auto_setup'

    def _puzzle_grid_order(self) -> tuple:
        cfg = getattr(getattr(self, 'config', None), 'WorldExplore', None)
        return parse_puzzle_grid_order(getattr(cfg, 'PuzzleGridOrder', ''))

    def _puzzle_grid_is_open(self, image=None) -> bool:
        """True if the 9-slot `奇波解谜网格` overlay is currently open on screen."""
        img = self.device.image if image is None else image
        title = OCR_PUZZLE_GRID_TITLE.ocr_single_line(img).replace(' ', '')
        return has_any_word(title, '奇波解谜', '解谜技能')

    def _open_puzzle_grid(self, hold_s: float = 1.3, retries: int = 2) -> bool:
        """
        Long-press `KIBO_PUZZLE_BUTTON (970, 404)` via contact 0 to open the 9-slot `奇波解谜网格`
        (guide_pic 8801: 长按奇波技能按钮，可呼出奇波解谜网格). Dismounts first if mounted so the
        Kibo skill button is visible on the HUD. Automatically waits and retries via screenshot loop
        if the game shows `已经唤出奇波啦,请稍等一会` (previous Kibo still despawning on the field).
        """
        if hasattr(self, 'ensure_on_foot'):
            self.ensure_on_foot()
        from module.device.control import TouchBuilder
        cx, cy = KIBO_PUZZLE_BUTTON.button[:2]
        x2, y2 = KIBO_PUZZLE_BUTTON.button[2:]
        mx, my = (cx + x2) // 2, (cy + y2) // 2
        hold_ms = max(int(hold_s * 1000), 100)
        for attempt in range(retries + 1):
            if hasattr(self.device, 'maatouch_send') or hasattr(self.device, 'touch_send'):
                TouchBuilder(self.device, contact=0).down(mx, my).commit().wait(hold_ms).up().commit().send()
            elif hasattr(self.device, 'long_click'):
                self.device.long_click(KIBO_PUZZLE_BUTTON, duration=(hold_s, hold_s + 0.1))
            else:
                return False
            busy_toast = False
            check_timer = Timer(2.4, count=4).start()
            for _ in self.loop(timeout=5.5):
                title = OCR_PUZZLE_GRID_TITLE.ocr_single_line(self.device.image).replace(' ', '')
                if has_word(title, '奇波解谜') or has_word(title, '解谜技能'):
                    return True
                if has_word(title, '已经唤出') or has_word(title, '请稍等'):
                    busy_toast = True
                    break
                if check_timer.reached():
                    break
            if busy_toast and attempt < retries:
                logger.info('WorldCollectibles: Kibo still summoned on field, waiting for despawn before opening grid')
                cooldown = Timer(2.5, count=3).start()
                for _ in self.loop(timeout=5):
                    if cooldown.reached():
                        break
                continue
            break
        if not self.is_in_main():
            self._close_puzzle_grid()
        return False

    def _close_puzzle_grid(self):
        """Close the 9-slot `奇波解谜网格` (or its `EXCHANGE` editor) cleanly back to `page_main` (no sleep)."""
        from assets.base.popup.asset import KIBO_EXCHANGE_CHECK, KIBO_EXCHANGE_CLOSE

        close_interval = Timer(1.0)
        for _ in self.loop(timeout=8):
            if self.is_in_main():
                return True
            if not close_interval.reached():
                continue
            if self.appear(KIBO_EXCHANGE_CHECK):
                if not self.appear_then_click(KIBO_EXCHANGE_CLOSE, interval=0.9):
                    self.device.click(PUZZLE_GRID_EDITOR_CLOSE)
                close_interval.reset()
                continue
            ed_txt = OCR_PUZZLE_GRID_EDITOR.ocr_single_line(self.device.image).replace(' ', '')
            if has_word(ed_txt, '选择奇波') or has_word(ed_txt, '奇波替换'):
                self.device.click(PUZZLE_GRID_EDITOR_CLOSE)
                close_interval.reset()
                continue
            self.device.click(PUZZLE_GRID_CLOSE)
            if hasattr(self.device, 'key_back'):
                self.device.key_back()
            close_interval.reset()
        return self.is_in_main()

    def ensure_puzzle_grid_ready(self, force: bool = False, keep_open: bool = False) -> bool:
        """
        Ensure the 9-slot `奇波解谜网格` is populated with all 9 puzzle elements (independent of the combat
        squad). When `PuzzleGrid == 'auto_setup'` and slots are empty, opens `编辑网格` and clicks in-game
        `一键装配` (automatically clearing any one-time first-open tutorial spotlights) before closing back
        to `page_main` (unless `keep_open=True` and the grid is already 9/9 populated).
        """
        mode = self._puzzle_grid_mode()
        if mode == 'squad_only':
            return False
        if getattr(self, '_puzzle_grid_ready', False) and not force:
            return True
        if mode == 'use_existing':
            self._puzzle_grid_ready = True
            return True

        logger.info('WorldCollectibles: checking 9-slot 奇波解谜网格 readiness (auto_setup)')
        if not self._open_puzzle_grid(hold_s=1.3):
            logger.warning('WorldCollectibles: failed to open 奇波解谜网格 for setup')
            return False
        populated = puzzle_grid_populated_slots(self.device.image)
        if len(populated) >= len(PUZZLE_GRID_SLOTS) and not force:
            logger.info('WorldCollectibles: 9-slot 奇波解谜网格 already 9/9 populated')
            self._puzzle_grid_ready = True
            self._puzzle_grid_empty = False
            if not keep_open:
                self._close_puzzle_grid()
            return True

        # Screenshot-driven state machine: open 编辑网格 -> click 一键装配 (absorbing first-open tutorial spotlights)
        from assets.base.popup.asset import KIBO_EXCHANGE_CHECK

        self._editing_puzzle_grid = True
        try:
            editor_open = False
            edit_interval = Timer(1.4)
            edit_taps = 0
            for _ in self.loop(timeout=10):
                if self.appear(KIBO_EXCHANGE_CHECK):
                    editor_open = True
                    break
                ed_txt = OCR_PUZZLE_GRID_EDITOR.ocr_single_line(self.device.image).replace(' ', '')
                if has_word(ed_txt, '选择奇波') or has_word(ed_txt, '奇波替换'):
                    editor_open = True
                    break
                if edit_taps >= 4 and edit_interval.reached():
                    break
                if edit_taps == 0 or edit_interval.reached():
                    edit_taps += 1
                    logger.info(f'WorldCollectibles: opening 奇波解谜网格 editor (attempt {edit_taps})')
                    self.device.click(PUZZLE_GRID_EDIT_BUTTON)
                    edit_interval.reset()
            if not editor_open:
                logger.warning('WorldCollectibles: 奇波解谜网格 editor did not open')
                self._close_puzzle_grid()
                return False

            equip_interval = Timer(1.3)
            equip_taps = 0
            for _ in self.loop(timeout=12):
                tut = OCR_PUZZLE_GRID_TUTORIAL.ocr_single_line(self.device.image).replace(' ', '')
                slot5 = self.device.image[355:405, 945:1015]
                if equip_taps > 0 and not has_word(tut, '一键装配') and float(slot5.std()) > 20.0:
                    logger.info('WorldCollectibles: 9-slot 奇波解谜网格 auto-equipped successfully!')
                    break
                if equip_taps >= 4 and equip_interval.reached():
                    break
                if equip_taps == 0 or equip_interval.reached():
                    equip_taps += 1
                    logger.info(f'WorldCollectibles: tapping 一键装配 on 奇波解谜网格 (attempt {equip_taps})')
                    self.device.click(PUZZLE_GRID_AUTO_EQUIP_BUTTON)
                    equip_interval.reset()

            self._puzzle_grid_ready = True
            self._puzzle_grid_empty = False
        finally:
            self._editing_puzzle_grid = False
        self._close_puzzle_grid()
        return True

    def _puzzle_trigger_still_present(self) -> bool:
        """True if either the golden puzzle halo or the '打开奇波轮盘...解谜' hint is still shown."""
        if not self.is_in_main():
            return False
        if is_puzzle_button_ready(self.device.image):
            return True
        hint_txt = OCR_PUZZLE_HINT.ocr_single_line(self.device.image)
        return is_puzzle_hint(hint_txt)

    def _try_puzzle_grid_slots(self, desc: str, element: str = '', single_shot: bool = False) -> bool:
        """
        Cast the matching element Kibo directly from the 9-slot `奇波解谜网格` (independent of the combat
        squad). Visually detects each slot's `PetElem` badge first (immune to `一键装配` `HomeLabour` slot
        shifts in `pagePetDecryptEditRoulette.lua`), falling back to `PuzzleGridOrder` / remaining populated
        slots when badges are absent or obscured.
        Requires either a cutscene/reward chest OR two consecutive clear frames whenever a puzzle trigger was
        active before casting so a wrong-element summon-cooldown blink never falsely reports solved.
        """
        mode = self._puzzle_grid_mode()
        if mode == 'squad_only' or getattr(self, '_puzzle_grid_empty', False):
            return False
        if self._puzzle_cast_refused(desc):
            return False
        had_trigger_before = self.is_in_main() and self._puzzle_trigger_still_present()
        already_open = False
        if mode == 'auto_setup' and not getattr(self, '_puzzle_grid_ready', False):
            if self.ensure_puzzle_grid_ready(keep_open=True):
                already_open = self._puzzle_grid_is_open()
        if not already_open and not self._open_puzzle_grid(hold_s=1.3):
            return False
        populated = puzzle_grid_populated_slots(self.device.image)
        if not populated:
            logger.info(f'Puzzle {desc}: 9-slot 奇波解谜网格 has no populated slots, closing safely')
            self._puzzle_grid_empty = True
            self._close_puzzle_grid()
            return False

        elem = (element or '').strip()
        order = self._puzzle_grid_order()
        preferred = puzzle_grid_slot_for_element(elem, order)
        slot_elements = puzzle_grid_detect_slot_elements(self.device.image, populated=populated)
        if slot_elements:
            det_str = ', '.join(
                f'{b.name.rsplit("_", 1)[-1]}:{"/".join(es)}' for b, es in slot_elements.items()
            )
            logger.info(f'Puzzle {desc}: detected grid slot elements [{det_str}]')

        ordered = []
        if slot_elements and elem:
            visual_matches = sorted(
                [b for b in populated if elem in slot_elements.get(b, ())],
                key=lambda b: 0 if slot_elements[b][0] == elem else 1,
            )
            unidentified = [b for b in populated if b not in slot_elements]
            if visual_matches:
                ordered.extend(visual_matches)
                if not single_shot:
                    for b in unidentified:
                        if b not in ordered:
                            ordered.append(b)
                    if preferred is not None and preferred in populated and preferred not in ordered:
                        ordered.append(preferred)
            else:
                if preferred is not None and preferred in unidentified:
                    ordered.append(preferred)
                for b in unidentified:
                    if b not in ordered:
                        ordered.append(b)
                if not ordered:
                    if single_shot:
                        logger.info(
                            f'Puzzle {desc}: {elem} badge not present in any populated grid slot, closing safely'
                        )
                        self._close_puzzle_grid()
                        return False
                    if preferred is not None and preferred in populated:
                        ordered.append(preferred)
                    ordered.extend([b for b in populated if b not in ordered][:2])
        elif preferred is not None and (preferred in populated or getattr(self, '_puzzle_grid_ready', False)):
            ordered.append(preferred)
            if not single_shot:
                # When the element is known and mapped to its exact slot, only try up to 2 fallback slots
                # in case a player manually rearranged slots without updating PuzzleGridOrder.
                ordered.extend([b for b in populated if b != preferred][:2])
        elif single_shot:
            self._close_puzzle_grid()
            return False
        else:
            ordered = list(populated)

        logger.info(
            f'Puzzle {desc}: casting via 9-slot 奇波解谜网格 '
            f'(element={element or "any"}, first={ordered[0].name}, candidates={len(ordered)}'
            f'{", direct-cast" if single_shot else ""})'
        )
        require_double_clear = had_trigger_before or not single_shot
        settle_s = 3.6 if (single_shot and had_trigger_before) else (2.2 if single_shot else 4.0)
        for idx, slot_btn in enumerate(ordered):
            if idx > 0 and not self._open_puzzle_grid(hold_s=1.3):
                break
            self.device.click(slot_btn)
            # Kibo summon -> cast -> puzzle break animation takes ~3.5-5.5s; poll via screenshot loop (no sleep).
            # Return immediately on cutscene or reward chest; whenever a trigger was active before casting,
            # require post-cast settle and 2 consecutive clear frames so a wrong-element summon-cooldown blink
            # never falsely claims solved.
            settle_min = Timer(settle_s, count=2).start()
            cast_timeout = Timer(6.6, count=5).start()
            chest_check_wait = Timer(1.6).start()
            fade_guard = Timer(1.3, count=2).start()
            clear_streak = 0
            for _ in self.loop(timeout=8.5):
                if not self.is_in_main():
                    if self._puzzle_grid_is_open(self.device.image) or not fade_guard.reached():
                        # Grid overlay still fading out right after slot tap
                        if cast_timeout.reached():
                            break
                        continue
                    self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=0.8)
                    logger.info(f'Puzzle {desc}: solved via {slot_btn.name} (cutscene/reward)')
                    return True
                if chest_check_wait.reached():
                    chest_check_wait.reset()
                    if self.interact_row(PUZZLE_REWARD_CHEST_INTERACTIONS) is not None:
                        logger.info(f'Puzzle {desc}: solved via {slot_btn.name} (reward chest spawned)')
                        return True
                if settle_min.reached():
                    if not self._puzzle_trigger_still_present():
                        clear_streak += 1
                        if not require_double_clear or clear_streak >= 2:
                            logger.info(f'Puzzle {desc}: solved via {slot_btn.name}')
                            return True
                    else:
                        clear_streak = 0
                if cast_timeout.reached() and clear_streak == 0:
                    break
        if not self.is_in_main():
            self._close_puzzle_grid()
        return False

    def _aim_at_puzzle_target(self, stop) -> None:
        """
        Align both camera forward and character facing toward `stop.position` before blind-casting a
        directional Kibo puzzle skill (e.g. `ast_level_pet_puzzle_area` `花苞(木)` `2500164` at `(327.4, 1004.4)`),
        so `PuzzleTriggerNode` (`解谜技能命中`) never whiffs when arrival left the camera facing 180° away.
        """
        if not hasattr(getattr(self, 'device', None), 'stuck_record_add'):
            return
        here = getattr(getattr(self, 'minimap', None), 'position', None)
        if here is None or not self.is_in_main():
            return
        dx = float(stop.position[0] - here[0])
        dz = float(stop.position[1] - here[1])
        dist = math.hypot(dx, dz)
        if dist < 0.75 and hasattr(self, '_nudge_goto'):
            from tasks.map.control.waypoint import Waypoint

            cam = getattr(self, 'map_camera', None)
            rad = math.radians((float(cam) + 180.0) % 360.0) if cam is not None else 0.0
            back_pt = (float(stop.position[0] + 1.65 * math.sin(rad)), float(stop.position[1] + 1.65 * math.cos(rad)))
            self._nudge_goto(Waypoint(back_pt, threshold=0.8, speed='walk', timeout=4.0), stop=stop)
            here = getattr(getattr(self, 'minimap', None), 'position', None) or here
            dx = float(stop.position[0] - here[0])
            dz = float(stop.position[1] - here[1])
            dist = math.hypot(dx, dz)
        if dist < 0.25:
            return
        bearing = math.degrees(math.atan2(dx, dz)) % 360.0
        if hasattr(self, 'camera_set'):
            self.camera_set(bearing, threshold=18, trials=4)
        if hasattr(self, 'joystick') and hasattr(self.joystick, 'steer'):
            flick_t = Timer(0.22, count=1).start()
            try:
                for _ in self.loop(timeout=1.2):
                    if not self.is_in_main() or flick_t.reached():
                        break
                    self.joystick.steer(bearing, run=False)
            finally:
                if hasattr(self.joystick, 'release'):
                    self.joystick.release()

    def _verify_minimap_icon_cleared(self, stop) -> Optional[bool]:
        """
        Verify whether an `ast_level_pet_puzzle_area` direct-reward (`ResultRewardUpload`, chestless) puzzle's
        unfinished HUD minimap marker (`MapMarkerType_23`) vanished after blind-casting:
        steps ~11.5m outside the centre player arrow (`MIN_RADAR_RADIUS_PX = 16.5`, ~9.5m) onto walkable terrain
        and samples `minimap_check_target_icon` across up to 4 frames.
        Returns `True` if confirmed vanished (`icon is False`), `False` if still present (`icon is True`),
        or `None` if inconclusive.
        """
        if not hasattr(getattr(self, 'device', None), 'stuck_record_add') or not self.is_in_main():
            return None
        plane = (
            getattr(stop.target, 'plane', None) if getattr(stop, 'target', None) is not None else None
        ) or getattr(getattr(self, 'minimap', None), 'plane', None)
        here = getattr(getattr(self, 'minimap', None), 'position', None)
        if not plane or here is None:
            return None
        from tasks.map.control.waypoint import Waypoint
        from tasks.map.minimap.radar import minimap_check_target_icon

        stop_kind = getattr(stop, 'kind', '') or (
            getattr(stop.target, 'kind', '') if getattr(stop, 'target', None) is not None else 'kibo_puzzle'
        )
        base_rad = math.atan2(here[0] - stop.position[0], here[1] - stop.position[1])
        probe_pt = None
        walk = self.nav_walk(plane) if hasattr(self, 'nav_walk') and self._has_nav_context() else None
        mesh = getattr(walk, 'mesh', None) if walk is not None else None
        stop_h = getattr(stop.target, 'height', None) if getattr(stop, 'target', None) is not None else None
        for deg_off in (0, 45, -45, 90, -90, 135, -135, 180):
            ang = base_rad + math.radians(deg_off)
            cand = (float(stop.position[0] + 11.8 * math.sin(ang)), float(stop.position[1] + 11.8 * math.cos(ang)))
            if mesh is not None and stop_h is not None:
                near_y = [
                    abs(float(mesh.height(tr, cand)) - float(stop_h))
                    for tr in mesh.candidates(cand, radius=2.2)
                ]
                if not near_y or min(near_y) > 4.0:
                    continue
            probe_pt = cand
            break
        if probe_pt is None:
            probe_pt = (
                float(stop.position[0] + 11.8 * math.sin(base_rad)),
                float(stop.position[1] + 11.8 * math.cos(base_rad)),
            )
        if hasattr(self, 'goto_no_chest_detour'):
            self.goto_no_chest_detour(Waypoint(probe_pt, threshold=2.0, speed='run', timeout=10.0))
        absent_hits = 0
        # The icon of a place comes up late too
        absent = Timer(1., count=1)
        present_hits = 0
        sample_t = Timer(1.6, count=4).start()
        for _ in self.loop(timeout=3.0):
            if not self.is_in_main():
                break
            upd = self.minimap.update(self.device.image) if hasattr(self.minimap, 'update') else None
            p_now = getattr(upd, 'position', None)
            if stop_kind == 'minigame':
                # The tracker retains its previous position through missing frames. A blank patch
                # projected from that stale position does not show that the challenge marker cleared.
                if p_now is None or upd.similarity < 0.68 or upd.inlier < 0.42:
                    absent_hits = 0
                    absent.clear()
                    continue
            else:
                p_now = p_now or getattr(self.minimap, 'position', None)
            verdict = minimap_check_target_icon(
                self.device.image, int(plane), p_now, tuple(stop.position), stop_kind
            )
            if verdict is False:
                absent_hits += 1
                if absent.start().reached():
                    return True
            elif verdict is True:
                if stop_kind == 'minigame':
                    absent_hits = 0
                    absent.clear()
                present_hits += 1
                if present_hits >= 2:
                    return False
            elif stop_kind == 'minigame':
                absent_hits = 0
                absent.clear()
            if sample_t.reached():
                break
        if stop_kind != 'minigame' and absent_hits > 0 and present_hits == 0:
            return True
        if present_hits > 0 and absent_hits == 0:
            return False
        return None

    def _minimap_stop_icon_state(self, stop) -> Optional[bool]:
        """
        Return the minimap radar approach verdict for `stop` (`True` = unfinished icon seen on minimap,
        `False` = clean base-map terrain confirmed with no icon across >= 2 frames, `None` = inconclusive).
        """
        obs = getattr(self, '_minimap_target_obs', None)
        if obs is None or stop is None:
            return None
        target = getattr(stop, 'target', None)
        stop_key = getattr(target, 'key', '') if target is not None else ''
        if stop_key and obs.target_key:
            if obs.target_key != stop_key:
                return None
        elif math.dist(obs.target_pos, stop.position) > 1.0:
            return None
        return obs.state

    def _should_blind_cast_puzzle(self, stop) -> bool:
        """
        Only blind-cast on `no puzzle trigger present` when:
        1. The minimap radar did NOT already confirm the puzzle icon is absent (`False`), AND
        2. The sub-region's official `探索度` puzzle counter is unknown or still incomplete (`done < total`)
           and this target was not already verified `done`.
        Prevents opening `奇波解谜网格` repeatedly at already-cleared puzzle monuments (Issue #12).
        """
        if self._minimap_stop_icon_state(stop) is False:
            return False
        target = getattr(stop, 'target', None)
        if target is None:
            return True
        rec = getattr(self, '_active_route_record', None)
        if rec is not None:
            entry = rec.entries.get(target.key)
            if isinstance(entry, dict) and entry.get('status') == 'done':
                return False
        pid = int(getattr(target, 'plane', 0) or 0)
        rid = int(getattr(target, 'region', 0) or 0)
        if pid and rid and hasattr(getattr(self, 'config', None), 'config_name'):
            try:
                from tasks.explore.region_plan import ExplorePanelStore

                store = ExplorePanelStore.for_config(self.config)
                if store is not None:
                    reg = (store.planes.get(str(pid), {}).get('regions') or {}).get(str(rid))
                    puz = reg.get('puzzle') if isinstance(reg, dict) else None
                    if (
                        isinstance(puz, (list, tuple))
                        and len(puz) == 2
                        and int(puz[1]) > 0
                        and int(puz[0]) >= int(puz[1])
                    ):
                        return False
            except Exception:
                pass
        return True

    def _is_puzzle_in_battle(self) -> bool:
        """
        Detect whether nearby wild mobs have placed the player into open-world battle
        (`ast_level_pet_puzzle_chest_double_02` Node 77/87 `GameStateIsBattle` disables puzzle
        and double-chest triggers until combat exits).
        """
        if hasattr(self, 'is_combat_executing') and self.is_combat_executing():
            return True
        img = getattr(getattr(self, 'device', None), 'image', None)
        if img is None:
            return False
        from tasks.combat.enemy import enemy_bars
        if enemy_bars(img):
            return True
        for res in OCR_EGG_PROMPT.detect_and_ocr(img):
            txt_e = res.ocr_text.replace(' ', '')
            if 'Lv.' in txt_e or 'LV.' in txt_e:
                return True
        return False

    def _puzzle_cast_refused(self, desc: str) -> bool:
        """
        A kibo skill for a puzzle hits what stands around it as well.

        Returns:
            bool: True to cast nothing, enemies that may be special kibo are near and are left alone (field_strict)
        """
        if not self.field_strict() or not self._is_puzzle_in_battle() or not self.field_must_leave():
            return False
        self.field_unproven_log(f'解谜 {desc} 旁边的敌人', f'Enemies next to puzzle {desc}')
        return True

    def _open_puzzle_reward_chest(self, stop, desc: str, wait_spawn: float = 1.2) -> bool:
        """
        Open any freshly spawned or unsealed puzzle reward chest around `stop` (`CHEST_INTERACTIONS`
        plus `'开启'` / `'打开'` from `ast_level_pet_puzzle_chest_double_02` Node 121 `EntityInteract`,
        waiting up to `wait_spawn` seconds for `999004/999008` `disappearTime = 5.0s` rock dissolve,
        plus `harvest_nearby_chests` within 20 m with `chest_detour=True`).
        """
        from tasks.chest.chest import CHEST_INTERACTIONS
        from tasks.map.control.waypoint import Waypoint
        from tasks.map.route.planner import RouteStop

        if not self.is_in_main():
            self.close_overlay_to_main(timeout=6.0, settle=0.6)
        if not self.is_in_main():
            logger.warning(f'Puzzle {desc}: still off page_main after closing overlay, skipping reward chest scan')
            return False
        wait_s = max(float(wait_spawn), 1.2)
        reward_interactions = (
            [*PUZZLE_REWARD_CHEST_INTERACTIONS, WorldInteraction_2, WorldInteraction_3]
            if wait_s >= 4.0
            else PUZZLE_REWARD_CHEST_INTERACTIONS
        )
        settle_t = Timer(wait_s, count=2).start()
        for _ in self.loop(timeout=wait_s + 2.8):
            if self.interact_row(reward_interactions) is not None:
                break
            if settle_t.reached():
                break
        opened = 0

        def _claim_puzzle_chest_row() -> bool:
            if self.interact_row(CHEST_INTERACTIONS) is not None and hasattr(self, 'chest_open'):
                prev = getattr(self, 'chest_detour', False)
                self.chest_detour = True
                try:
                    if self.chest_open(RouteStop(position=stop.position, kind='chest')) == DONE:
                        return True
                finally:
                    self.chest_detour = prev
            if self.interact_row(reward_interactions) is not None:
                logger.info(f'Puzzle {desc}: tapping unsealed double-chest row (开启/调查/宝箱) for ResultRewardUpload')
                if self.interact_until_gone(
                    reward_interactions, wait=2.5, taps=3, retap=2.2, settle=1.5
                ):
                    self.device.screenshot()
                    if not self.is_in_main():
                        self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=0.8)
                    return True
            return False

        if _claim_puzzle_chest_row():
            opened += 1
        elif wait_s >= 4.0 and hasattr(self, '_nudge_goto'):
            # Prefabs `999004`/`999008` place `pre_common_active_chest_new_lv02` at `localPos=(-0.40, 0.01, -1.71)`
            # (`1.76m` off at arbitrary `0..360°` world yaw, with `interactHeroAngle='0#225'`). Sweep all 4 quadrants
            # & cardinals so every yaw is approached within `< 0.7m`, and catch late `Hero_Enter` activation too!
            late_casted = False
            cleared_chest_aggro = False
            sp_id = stop.target.spawner if stop.target is not None else 0
            elem_late = ((puzzle_spawner_meta(sp_id) or {}).get('element') or '') if sp_id else ''
            ring_offsets = (
                (0.0, 0.0),
                (1.5, 0.0), (-1.5, 0.0), (0.0, 1.5), (0.0, -1.5),
                (-1.2, 1.2), (1.2, -1.2), (-1.2, -1.2), (1.2, 1.2),
            )
            restart_full_ring = False
            for dx, dz in ring_offsets:
                pt = (float(stop.position[0] + dx), float(stop.position[1] + dz))
                here = getattr(getattr(self, 'minimap', None), 'position', None)
                if here is not None and math.dist(here, pt) > 0.9:
                    self._nudge_goto(Waypoint(pt, threshold=0.85, speed='walk', timeout=4.5), stop=stop)
                if _claim_puzzle_chest_row():
                    opened += 1
                    break
                if (
                    not cleared_chest_aggro
                    and hasattr(self, 'field_fight')
                    and self.is_in_main()
                    and self._is_puzzle_in_battle()
                ):
                    cleared_chest_aggro = True
                    if hasattr(self, 'field_special_kibo') and self.field_special_kibo() is not None:
                        logger.warning(f'Puzzle {desc}: special/shiny kibo nearby during chest scan, zero-attack abort')
                        return False
                    logger.info(f'Puzzle {desc}: clearing aggroed mob suppressing Step-2 reward chest prompt')
                    if self.field_fight(timeout=45, provoke=False, shiny_action='abort') in FIELD_REFUSED:
                        return False
                    if hasattr(self, 'ensure_on_foot'):
                        self.ensure_on_foot()
                    self._nudge_goto(
                        Waypoint(tuple(stop.position), threshold=0.85, speed='walk', timeout=5.0), stop=stop
                    )
                    if _claim_puzzle_chest_row():
                        opened += 1
                        break
                    # `GameStateIsBattle` can cancel Step 1 (`调查` -> cast) if combat started mid-cast: re-run Step 1!
                    if not late_casted and elem_late and self.is_in_main():
                        if self.interact_row(PUZZLE_INTERACTIONS) is not None:
                            self.interact_until_gone(PUZZLE_INTERACTIONS, wait=1.8, taps=2, retap=1.5, settle=0.8)
                        late_casted = True
                        logger.info(f'Puzzle {desc}: re-casting mapped {elem_late} slot after clearing aggroed mob')
                        if self._try_puzzle_grid_slots(desc, element=elem_late, single_shot=False):
                            dissolve_t = Timer(wait_s, count=2).start()
                            for _ in self.loop(timeout=wait_s + 2.8):
                                if self.interact_row(reward_interactions) is not None or dissolve_t.reached():
                                    break
                            if _claim_puzzle_chest_row():
                                opened += 1
                                break
                            restart_full_ring = True
                            break
                if not late_casted and elem_late and self.is_in_main():
                    hint_now = OCR_PUZZLE_HINT.ocr_single_line(self.device.image)
                    if is_puzzle_button_ready(self.device.image) or is_puzzle_hint(hint_now):
                        late_casted = True
                        logger.info(
                            f'Puzzle {desc}: on-foot nudge activated puzzle trigger at {pt}, '
                            f'casting mapped {elem_late} slot & waiting for chest'
                        )
                        if self._try_puzzle_grid_slots(desc, element=elem_late, single_shot=False):
                            dissolve_t = Timer(wait_s, count=2).start()
                            for _ in self.loop(timeout=wait_s + 2.8):
                                if self.interact_row(reward_interactions) is not None:
                                    break
                                if dissolve_t.reached():
                                    break
                            if _claim_puzzle_chest_row():
                                opened += 1
                                break
                            restart_full_ring = True
                            break
            if opened == 0 and restart_full_ring:
                # Re-sweep all ring_offsets from index 0 after late `Hero_Enter` cast + 5s rock dissolve so
                # offsets visited before the seal broke (e.g. `(0, 0)`, `(+1.5, 0)`, `(-1.5, 0)`) are re-probed!
                for dx2, dz2 in ring_offsets:
                    pt2 = (float(stop.position[0] + dx2), float(stop.position[1] + dz2))
                    here2 = getattr(getattr(self, 'minimap', None), 'position', None)
                    if here2 is not None and math.dist(here2, pt2) > 0.9:
                        self._nudge_goto(Waypoint(pt2, threshold=0.85, speed='walk', timeout=4.5), stop=stop)
                    if _claim_puzzle_chest_row():
                        opened += 1
                        break
        if opened == 0 and hasattr(self, 'harvest_nearby_chests'):
            opened += self.harvest_nearby_chests(anchor_pos=None, max_chests=2, radius=20.0, look_around=True)
        if opened > 0:
            logger.info(f'Puzzle {desc}: claimed {opened} spawned reward chest(s)')
            return True
        return False

    def _find_wall_mural_viewing_ledge(self, stop) -> Optional[tuple]:
        """
        For a wall-mounted puzzle (`not _has_upper_platform_surface(stop)`, e.g. `迹影崖谷` `缺损壁画` `2610099`
        at `(103.8, 285.1, y=198.5)` painted `+10.6 m` above the `y=187.9 m` tunnel floor), locate an open-air
        elevated viewing ledge within `6.5 m` horizontally and `stop_h - 7.0 .. stop_h + 2.5 m` vertically
        (e.g. `(105.6, 281.7, y=192.54)`, `7.1 m < 7.5 m` 3D range from the mural with clear sky overhead).
        """
        target = getattr(stop, 'target', None)
        if target is None or not getattr(target, 'height', None) or not self._has_nav_context():
            return None
        plane = getattr(target, 'plane', None) or getattr(getattr(self, 'minimap', None), 'plane', None)
        if not plane or not hasattr(self, 'nav_walk'):
            return None
        walk = self.nav_walk(plane)
        mesh = getattr(walk, 'mesh', None) if walk is not None else None
        if mesh is None:
            return None
        stop_h = float(target.height)
        cur_h = getattr(self, 'nav_height', None)
        if cur_h is None:
            here = getattr(getattr(self, 'minimap', None), 'position', None) or stop.position
            below_here = [
                float(mesh.height(tr, here))
                for tr in mesh.candidates(here, radius=2.0)
                if float(mesh.height(tr, here)) < stop_h - 3.5
            ]
            cur_h = max(below_here) if below_here else None
        if cur_h is None or stop_h - float(cur_h) <= 6.5:
            return None
        best = []
        for tr in mesh.candidates(stop.position, radius=6.5):
            cx, cz = float(mesh.centres[tr, 0]), float(mesh.centres[tr, 1])
            cy = float(mesh.height(tr, (cx, cz)))
            if not ((stop_h - 7.0) <= cy <= (stop_h + 2.5) and cy > float(cur_h) + 2.5):
                continue
            if hasattr(self, 'nav_has_roof_above') and self.nav_has_roof_above(plane, (cx, cz), cy):
                continue
            d3 = math.hypot(math.dist((cx, cz), stop.position), stop_h - cy)
            if d3 <= 7.4:
                best.append((d3, (cx, cz), cy))
        if not best:
            return None
        best.sort(key=lambda item: item[0])
        return best[0][1], best[0][2]

    def collect_puzzle(self, stop) -> str:
        """
        Solve an open-world Kibo / Spirit / Creature puzzle (`kibo_puzzle`, `spirit_puzzle`, `creature_puzzle`,
        10 EXP each, 186 total across all 3 planes spanning all 9 elements).
        - If golden halo lights up on the active Kibo, taps `KIBO_PUZZLE_BUTTON` once first.
        - When `PuzzleGrid != 'squad_only'` (default `auto_setup` / `use_existing`), immediately casts the
          exact matching element slot from the 9-slot `奇波解谜网格` (independent of combat squad!), so all
          9 elements (`火/风/地/木/冰/水/雷/光/暗`) solve without ever changing combat teammates.
        - Falls back to cycling the 2 combat-squad teammates when `PuzzleGrid == 'squad_only'` or if the
          9-slot grid did not resolve the puzzle, then opens any spawned reward chest.
        """
        import time as _time

        spawner = stop.target.spawner if stop.target is not None else 0
        stop_kind = getattr(stop, 'kind', '') or (getattr(stop.target, 'kind', '') if stop.target is not None else '')
        is_creature = stop_kind == 'creature_puzzle' or spawner in (999004, 999006, 999008)
        is_spirit = stop_kind == 'spirit_puzzle'
        is_live = hasattr(getattr(self, 'device', None), 'stuck_record_add')
        chest_wait_s = 6.5 if is_creature else 1.2
        meta = puzzle_spawner_meta(spawner) if spawner else None
        elem = (meta.get('element') or '') if meta else ''
        desc = f"{meta['name']}({elem})" if meta and meta.get('name') else str(stop)
        logger.info(f'Collect puzzle {desc} at {stop}')

        if hasattr(self, 'ensure_on_foot'):
            self.ensure_on_foot()
        radar_state = self._minimap_stop_icon_state(stop)
        here = getattr(getattr(self, 'minimap', None), 'position', None)
        if (
            radar_state is False
            and self.is_in_main()
            and not self._is_standing_on_overhead_roof(stop)
            and (here is None or math.dist(here, stop.position) <= 4.5)
        ):
            if self.interact_row(PUZZLE_REWARD_CHEST_INTERACTIONS) is not None:
                self._open_puzzle_reward_chest(stop, desc)
                self.collected_counts['puzzle'] += 1
                return DONE
            hint_fast = OCR_PUZZLE_HINT.ocr_single_line(self.device.image)
            if (
                not is_puzzle_button_ready(self.device.image)
                and not is_puzzle_hint(hint_fast)
                and self.interact_row(PUZZLE_INTERACTIONS) is None
            ):
                logger.info(
                    f'Puzzle {desc}: minimap radar confirmed no unfinished icon on approach '
                    f'(already solved, skipping blind-cast)'
                )
                self.collected_counts['puzzle'] += 1
                return DONE
        # If arrival stopped ~1-4m away (especially `creature_puzzle` 999004/999006/999008 where `'调查'`/`'开启'`
        # only triggers within ~1.2m), walk squarely into trigger range before checking prompts.
        nudge_min = 0.95 if is_creature else 1.8
        nudge_tol = 0.85 if is_creature else 1.2
        if here is not None and nudge_min < math.dist(here, stop.position) <= 4.5 and hasattr(self, 'goto'):
            from tasks.map.control.waypoint import Waypoint
            logger.info(f'Puzzle {desc}: nudging {math.dist(here, stop.position):.1f}m closer to trigger radius')
            nudge_wp = Waypoint(tuple(stop.position), threshold=nudge_tol, speed='walk', timeout=6.0)
            if is_creature:
                self._nudge_goto(nudge_wp, stop=stop)
            else:
                self.goto_no_chest_detour(nudge_wp)

        grid_enabled = self._puzzle_grid_mode() != 'squad_only' and not getattr(self, '_puzzle_grid_empty', False)
        prefer_grid_first = (
            grid_enabled
            and bool(elem)
            and puzzle_grid_slot_for_element(elem, self._puzzle_grid_order()) is not None
        )
        wait_timer = Timer(2.5, count=3).start()
        tapped = 0
        tapped_investigate = False
        saw_hint = False
        grid_tried = False
        grid_solved = False
        climbed_upper = False
        climb_arrived = True
        cleared_aggro = False
        retriggered_area = False
        squad_swaps = 0
        cast_t0 = None
        for _ in self.loop(timeout=26):
            if not self.is_in_main():
                self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=1.0)
                break
            halo = is_puzzle_button_ready(self.device.image)
            if not halo and is_creature and self.interact_row(PUZZLE_REWARD_CHEST_INTERACTIONS) is not None:
                # Already-unsealed `creature_puzzle` (`CurrentStep == 1`, e.g. 迹影崖谷 3600774): tap `'开启'` now!
                if self._open_puzzle_reward_chest(stop, desc):
                    self.collected_counts['puzzle'] += 1
                    return DONE
            if not halo and not saw_hint:
                hint_txt = OCR_PUZZLE_HINT.ocr_single_line(self.device.image)
                if is_puzzle_hint(hint_txt):
                    saw_hint = True
            if (halo or saw_hint) and self._puzzle_cast_refused(desc):
                return SKIP
            # When the required element is known and mapped on the 9-slot 奇波解谜网格,
            # open the grid and cast the exact element FIRST instead of blindly tapping
            # KIBO_PUZZLE_BUTTON (which summons a wrong-element active Kibo and locks the
            # grid behind `已经唤出奇波啦,请稍等一会` for ~6s).
            if (halo or saw_hint) and prefer_grid_first and not grid_tried:
                grid_tried = True
                cast_t0 = _time.monotonic()
                if self._try_puzzle_grid_slots(desc, element=elem):
                    tapped += 1
                    grid_solved = True
                    break
                wait_timer = Timer(1.2, count=1).start()
                continue
            if halo:
                if tapped == 0 and self.click_interval(KIBO_PUZZLE_BUTTON, interval=2.5):
                    logger.info(f'Puzzle {desc}: tapped golden-halo KIBO_PUZZLE_BUTTON (#1)')
                    tapped += 1
                    wait_timer = Timer(2.8, count=3).start()
                    continue
                if tapped > 0 and wait_timer.reached():
                    # Try the 9-slot element-targeted puzzle grid first when enabled (no squad cycling needed!)
                    if grid_enabled and not grid_tried:
                        grid_tried = True
                        if self._try_puzzle_grid_slots(desc, element=elem):
                            tapped += 1
                            grid_solved = True
                            break
                    # Fallback: cycle through the other 2 squad characters (each carries a Kibo)
                    if squad_swaps < len(SIDE_PORTRAITS):
                        slot_btn = SIDE_PORTRAITS[squad_swaps]
                        squad_swaps += 1
                        logger.info(
                            f'Puzzle {desc}: halo stayed lit, cycling squad teammate #{squad_swaps} ({slot_btn.name})'
                        )
                        self.device.click(slot_btn)
                        swap_wait = Timer(1.2, count=2).start()
                        for _ in self.loop(timeout=4):
                            if not self.is_in_main() or swap_wait.reached():
                                break
                        if self.is_in_main() and is_puzzle_button_ready(self.device.image):
                            self.device.click(KIBO_PUZZLE_BUTTON)
                            tapped += 1
                            logger.info(f'Puzzle {desc}: tapped KIBO_PUZZLE_BUTTON (#{tapped}) after squad swap')
                        wait_timer = Timer(3.2, count=3).start()
                        continue
                    break
            row = self.interact_row(PUZZLE_INTERACTIONS) if not halo else None
            if row is not None:
                if self.click_interval(row, interval=2.0):
                    tapped += 1
                    tapped_investigate = True
                    wait_timer = Timer(2.5, count=3).start()
                    continue
            if wait_timer.reached():
                if (
                    not halo
                    and not cleared_aggro
                    and (is_live or getattr(self, '_force_puzzle_aggro_check', False))
                    and hasattr(self, 'field_fight')
                    and self.is_in_main()
                    and self._is_puzzle_in_battle()
                ):
                    # `ast_level_pet_puzzle_chest_double_02` Node 77/87 (`GameStateIsBattle`):
                    # `"进战了，取消解谜物件逻辑"` disables puzzle triggers (including right after `调查`, e.g. 1300847
                    # aggroing `Lv.10 滚地犰` at 11.6m) until combat exits!
                    cleared_aggro = True
                    if hasattr(self, 'field_special_kibo') and self.field_special_kibo() is not None:
                        logger.warning(f'Puzzle {desc}: special/shiny kibo nearby, skipping with zero attacks')
                        return SKIP
                    logger.info(f'Puzzle {desc}: clearing aggroed nearby mob suppressing puzzle trigger')
                    if self.field_fight(timeout=45, provoke=False, shiny_action='abort') in FIELD_REFUSED:
                        return SKIP
                    if hasattr(self, 'ensure_on_foot'):
                        self.ensure_on_foot()
                    if hasattr(self, '_nudge_goto'):
                        from tasks.map.control.waypoint import Waypoint
                        here_pf = getattr(getattr(self, 'minimap', None), 'position', None)
                        d_pf = math.dist(here_pf, stop.position) if here_pf is not None else 0.0
                        if d_pf > 3.5 and hasattr(self, 'goto_no_chest_detour'):
                            # Combat chased a mob up to ~25m away (e.g. `迷迹森林 (-359.5, 298.8)`): sprint back first
                            # so a 6s slow walk nudge never times out 20m away from the puzzle trigger!
                            run_to = min(max(d_pf / 2.2 + 6.0, 12.0), 30.0)
                            self.goto_no_chest_detour(
                                Waypoint(tuple(stop.position), threshold=2.0, speed='run', timeout=run_to)
                            )
                        self._nudge_goto(
                            Waypoint(tuple(stop.position), threshold=nudge_tol, speed='walk', timeout=7.5),
                            stop=stop,
                        )
                    if tapped_investigate and self.interact_row(PUZZLE_INTERACTIONS) is not None:
                        tapped_investigate = False
                        tapped = max(0, tapped - 1)
                    wait_timer = Timer(2.8, count=3).start()
                    continue
                if tapped_investigate and not grid_tried and prefer_grid_first and self.is_in_main():
                    # `spawner=999006` (`creature_puzzle` 风, blueprint 300093): clicking `'调查'` reveals the
                    # disguised wind spirit without lighting a golden halo when the active Kibo is non-风;
                    # immediately cast `elem` from the 9-slot `奇波解谜网格` to break the seal & spawn `'开启'`.
                    grid_tried = True
                    cast_t0 = _time.monotonic()
                    logger.info(f'Puzzle {desc}: post-调查 reveal, casting mapped {elem} slot via 9-slot grid')
                    if self._try_puzzle_grid_slots(desc, element=elem, single_shot=True):
                        grid_solved = True
                    break
                if not halo and saw_hint:
                    # Hint active without golden halo on active Kibo -> cast exact element via 9-slot grid first!
                    if grid_enabled and not grid_tried:
                        grid_tried = True
                        if self._try_puzzle_grid_slots(desc, element=elem):
                            tapped += 1
                            grid_solved = True
                            break
                    if squad_swaps < len(SIDE_PORTRAITS):
                        slot_btn = SIDE_PORTRAITS[squad_swaps]
                        squad_swaps += 1
                        logger.info(
                            f'Puzzle {desc}: hint active without halo, checking squad teammate #{squad_swaps} '
                            f'({slot_btn.name})'
                        )
                        self.device.click(slot_btn)
                        swap_wait = Timer(1.2, count=2).start()
                        for _ in self.loop(timeout=4):
                            if not self.is_in_main() or swap_wait.reached():
                                break
                        if self.is_in_main() and is_puzzle_button_ready(self.device.image):
                            self.device.click(KIBO_PUZZLE_BUTTON)
                            tapped += 1
                            logger.info(f'Puzzle {desc}: teammate halo ready, tapped KIBO_PUZZLE_BUTTON (#{tapped})')
                            wait_timer = Timer(3.2, count=3).start()
                        else:
                            wait_timer = Timer(0.6, count=1).start()
                        continue
                if (
                    tapped == 0
                    and not halo
                    and not saw_hint
                    and is_creature
                    and not retriggered_area
                    and (is_live or getattr(self, '_force_creature_retrigger', False))
                    and hasattr(self, '_nudge_goto')
                ):
                    # `ast_level_pet_puzzle_chest_double_02` Node 89 (`EntityStateIsFly`):
                    # air-dropping directly inside the trigger volume suppresses `Hero_Enter` activation
                    # until the hero steps outside and re-enters on foot!
                    retriggered_area = True
                    from tasks.map.control.waypoint import Waypoint
                    step_out = (float(stop.position[0] + 2.4), float(stop.position[1] + 2.4))
                    logger.info(f'Puzzle {desc}: stepping 3.4m across trigger boundary on foot to refresh Hero_Enter')
                    self._nudge_goto(Waypoint(step_out, threshold=0.9, speed='walk', timeout=4.5), stop=stop)
                    self._nudge_goto(
                        Waypoint(tuple(stop.position), threshold=nudge_tol, speed='walk', timeout=5.0), stop=stop
                    )
                    wait_timer = Timer(2.5, count=3).start()
                    continue
                if (
                    tapped == 0
                    and not halo
                    and not saw_hint
                    and not climbed_upper
                    and hasattr(getattr(self, 'config', None), 'config_name')
                    and hasattr(self, 'nav_fly_allowed')
                    and self.nav_fly_allowed()
                    and hasattr(self, '_goto_fly')
                ):
                    if (
                        (self._target_above_ground(stop) > 2.0 or self._target_has_lower_ground(stop))
                        and self._has_upper_platform_surface(stop)
                    ):
                        climbed_upper = True
                        logger.info(f'Puzzle {desc}: no trigger on lower ground, climbing onto upper platform')
                        climb_arrived = bool(self._climb_to_upper_platform(stop, threshold=1.5))
                        if hasattr(self, 'ensure_on_foot'):
                            self.ensure_on_foot()
                        wait_timer = Timer(2.5, count=3).start()
                        continue
                    if not self._has_upper_platform_surface(stop):
                        ledge = self._find_wall_mural_viewing_ledge(stop)
                        if ledge is not None:
                            from tasks.map.control.waypoint import Waypoint
                            ledge_xy, ledge_y = ledge
                            climbed_upper = True
                            logger.info(
                                f'Puzzle {desc}: climbing onto open-air wall-mural viewing ledge '
                                f'({ledge_xy[0]:.1f}, {ledge_xy[1]:.1f}, y={ledge_y:.1f}m)'
                            )
                            if hasattr(self, 'fly_takeoff'):
                                self.fly_takeoff(climb_s=2.8)
                            fly_r = self._goto_fly(
                                Waypoint(ledge_xy, threshold=1.5, height=ledge_y), end=True
                            )
                            climb_arrived = fly_r == ['arrive']
                            if hasattr(self, 'ensure_on_foot'):
                                self.ensure_on_foot()
                            wait_timer = Timer(2.5, count=3).start()
                            continue
                if tapped > 0 and squad_swaps < len(SIDE_PORTRAITS):
                    recheck = Timer(0.8, count=2).start()
                    for _ in self.loop(timeout=3):
                        if not self.is_in_main() or is_puzzle_button_ready(self.device.image) or recheck.reached():
                            break
                    if self.is_in_main() and is_puzzle_button_ready(self.device.image):
                        continue
                break

        self.device.screenshot()
        if not self.is_in_main():
            self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=1.0)
        if tapped:
            # Opportunistically open any reward chest spawned by solving the puzzle (`6.5s` for creature_puzzle 5s rock)
            opened_chest = (
                self._open_puzzle_reward_chest(stop, desc, wait_spawn=chest_wait_s)
                if chest_wait_s > 1.2
                else self._open_puzzle_reward_chest(stop, desc)
            )
            if (
                not grid_solved
                and not opened_chest
                and not grid_tried
                and grid_enabled
                and self.is_in_main()
                and is_puzzle_button_ready(self.device.image)
            ):
                grid_tried = True
                cast_t0 = _time.monotonic()
                if self._try_puzzle_grid_slots(desc, element=elem):
                    grid_solved = True
                    self.device.screenshot()
                    opened_chest = (
                        self._open_puzzle_reward_chest(stop, desc, wait_spawn=chest_wait_s)
                        if chest_wait_s > 1.2
                        else self._open_puzzle_reward_chest(stop, desc)
                    )
            if grid_solved or opened_chest or not self.is_in_main() or not is_puzzle_button_ready(self.device.image):
                # Poll briefly via screenshot loop for freshly spawned puzzle reward chest (no sleep)
                if not opened_chest and self.is_in_main():
                    chest_wait = Timer(1.0, count=2).start()
                    for _ in self.loop(timeout=3):
                        if not self.is_in_main():
                            break
                        if self._open_puzzle_reward_chest(stop, desc):
                            opened_chest = True
                            break
                        if chest_wait.reached():
                            break
                if is_creature and is_live and not opened_chest:
                    # Disguised creature puzzles (`spawner 999004 / 999006 / 999008`, e.g. `迷迹森林 400790`)
                    # often carry `statusReward = '6005303'` directly on the puzzle (`disappearTime = 1.5..5.0s`)
                    # with NO separate chest object: when `grid_solved` succeeded and both the `调查` row and the
                    # puzzle hint have cleared after waiting out `disappearTime`, accept as DONE unless minimap
                    # radar explicitly still shows an unfinished puzzle icon right at `stop.position`.
                    if grid_solved:
                        if cast_t0 is not None:
                            rem_cr = 5.2 - (_time.monotonic() - cast_t0)
                            if rem_cr > 0.2:
                                cr_t = Timer(rem_cr, count=2).start()
                                for _ in self.loop():
                                    if cr_t.reached():
                                        break
                                    if self._open_puzzle_reward_chest(stop, desc):
                                        opened_chest = True
                                        break
                                    self.ui_additional()
                        if not opened_chest:
                            self.device.screenshot()
                            still_prompt = (
                                self.interact_row(PUZZLE_INTERACTIONS) is not None
                                or self._puzzle_trigger_still_present()
                            )
                            if not still_prompt:
                                logger.info(
                                    f'Puzzle {desc}: direct-reward creature_puzzle solved via 9-slot grid '
                                    f'(no secondary chest spawned)'
                                )
                                self.collected_counts['puzzle'] += 1
                                return DONE
                    if not opened_chest:
                        logger.warning(
                            f'Puzzle {desc}: creature_puzzle finished without claiming unsealed chest/调查 -> FAILED'
                        )
                        return FAILED
                if is_spirit and is_live and cast_t0 is not None:
                    rem_sp = 5.2 - (_time.monotonic() - cast_t0)
                    if rem_sp > 0.2:
                        sp_t = Timer(rem_sp, count=2).start()
                        for _ in self.loop():
                            if sp_t.reached():
                                break
                            self.ui_additional()
                self.collected_counts['puzzle'] += 1
                return DONE
            elem_label = elem or 'matching'
            logger.info(
                f'Puzzle {desc}: golden halo stayed active after {tapped} taps '
                f'(likely needs {elem_label} kibo on 奇波解谜网格), skipping without marking collected'
            )
            return SKIP
        if saw_hint:
            if not grid_tried and grid_enabled and self._try_puzzle_grid_slots(desc, element=elem):
                self.device.screenshot()
                self._open_puzzle_reward_chest(stop, desc)
                self.collected_counts['puzzle'] += 1
                return DONE
            elem_label = elem or 'matching'
            logger.info(
                f'Puzzle {desc}: hint seen without ready golden halo (may require {elem_label} kibo), skipping'
            )
            return SKIP
        if climbed_upper and not climb_arrived:
            logger.warning(f'Puzzle {desc}: upper-platform climb fell short with no trigger, refusing false DONE')
            return FAILED
        here_end = getattr(getattr(self, 'minimap', None), 'position', None)
        if here_end is not None and math.dist(here_end, stop.position) > 4.2:
            logger.warning(
                f'Puzzle {desc}: ended {math.dist(here_end, stop.position):.1f}m away (>4.2m) with no trigger, FAILED'
            )
            return FAILED
        if self._is_standing_on_overhead_roof(stop):
            logger.warning(
                f'Puzzle {desc}: standing on overhead roof/cliff above target with no puzzle trigger, '
                f'refusing blind-cast / false DONE -> FAILED'
            )
            return FAILED
        logger.info(f'Puzzle {desc}: no puzzle trigger present')
        blind_casted = False
        blind_opened_chest = False
        if not grid_tried and prefer_grid_first and self.is_in_main() and self._should_blind_cast_puzzle(stop):
            # Active combat squad lacks this puzzle's element -> golden halo stays OFF and translucent
            # hint OCR can miss on bright terrain (live-verified on 丰饶谷地 冰/光/水/木 puzzles!).
            # Clear any aggroed nearby mob and align camera + facing toward `stop.position` first so
            # directional Kibo skills (`花苞(木)` `2500164`) hit `PuzzleTriggerNode` dead-on.
            if (
                is_live
                and not cleared_aggro
                and hasattr(self, 'field_fight')
                and self._is_puzzle_in_battle()
            ):
                if hasattr(self, 'field_special_kibo') and self.field_special_kibo() is not None:
                    logger.warning(f'Puzzle {desc}: special/shiny kibo nearby before blind-cast, skipping safely')
                    return SKIP
                logger.info(f'Puzzle {desc}: clearing aggroed nearby mob before aimed blind-cast')
                if self.field_fight(timeout=45, provoke=False, shiny_action='abort') in FIELD_REFUSED:
                    return SKIP
                if hasattr(self, 'ensure_on_foot'):
                    self.ensure_on_foot()
                if hasattr(self, 'goto_no_chest_detour'):
                    from tasks.map.control.waypoint import Waypoint

                    self.goto_no_chest_detour(
                        Waypoint(tuple(stop.position), threshold=1.6, speed='run', timeout=16.0)
                    )
            self._aim_at_puzzle_target(stop)
            logger.info(f'Puzzle {desc}: blind-casting mapped {elem} slot via 9-slot grid to guarantee solve')
            cast_t0 = _time.monotonic()
            blind_casted = bool(self._try_puzzle_grid_slots(desc, element=elem, single_shot=True))
            self.device.screenshot()
            if not self.is_in_main():
                self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=1.0)
        if self.is_in_main():
            if blind_casted and is_creature and is_live:
                # If blind-cast fired just outside `999006`'s tight `'调查'` range (e.g. 3600095 at 155.4, 437.4),
                # check whether `'调查'` surfaced after centering onto `stop.position` and cast once post-reveal!
                if not tapped_investigate and self.interact_row(PUZZLE_INTERACTIONS) is not None:
                    logger.info(f'Puzzle {desc}: late 调查 row surfaced at monument, tapping & re-casting {elem}')
                    if self.interact_until_gone(PUZZLE_INTERACTIONS, wait=1.8, taps=2, retap=1.5, settle=0.8):
                        self._try_puzzle_grid_slots(desc, element=elem, single_shot=True)
                blind_opened_chest = self._open_puzzle_reward_chest(stop, desc, wait_spawn=chest_wait_s)
            else:
                blind_opened_chest = self._open_puzzle_reward_chest(stop, desc)
        radar_cleared_direct = False
        if (
            radar_state is True
            and not blind_opened_chest
            and blind_casted
            and not is_creature
            and not is_spirit
            and self.is_in_main()
        ):
            # `ast_level_pet_puzzle_area.asset` (`花苞(木)` `6020290`, `空洞石碑(光)`, `菜鸡喷泉(冰)`, etc.)
            # grants `statusReward` directly via `ResultRewardUpload` without spawning a chest; verify solve
            # directly on the unoccluded HUD minimap radar ring (and retry 1 aimed shot if still present).
            cleared = self._verify_minimap_icon_cleared(stop)
            if cleared is False and hasattr(self, 'goto_no_chest_detour'):
                from tasks.map.control.waypoint import Waypoint

                logger.info(f'Puzzle {desc}: minimap icon still present after first cast -> aimed retry shot')
                self.goto_no_chest_detour(
                    Waypoint(tuple(stop.position), threshold=1.6, speed='walk', timeout=12.0)
                )
                self._aim_at_puzzle_target(stop)
                if self._try_puzzle_grid_slots(desc, element=elem, single_shot=True):
                    self.device.screenshot()
                    if not self.is_in_main():
                        self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=1.0)
                    cleared = self._verify_minimap_icon_cleared(stop)
            if cleared is True:
                logger.info(f'Puzzle {desc}: minimap radar confirmed unfinished icon vanished (direct-reward solved)')
                radar_cleared_direct = True
        if (
            radar_state is True
            and not blind_opened_chest
            and not radar_cleared_direct
            and not (blind_casted and is_spirit)
        ):
            logger.warning(
                f'Puzzle {desc}: minimap radar saw unfinished icon on approach, '
                f'but no puzzle trigger or reward chest activated -> FAILED'
            )
            return FAILED
        if is_spirit and is_live and cast_t0 is not None:
            rem_sp = 5.2 - (_time.monotonic() - cast_t0)
            if rem_sp > 0.2:
                sp_t = Timer(rem_sp, count=2).start()
                for _ in self.loop():
                    if sp_t.reached():
                        break
                    self.ui_additional()
        self.collected_counts['puzzle'] += 1
        return DONE

    def collect_facility(self, stop) -> str:
        """
        Build/repair a World Exploration Facility (`建造增效设施`, exploreType=2, 15 EXP each,
        interactRange=7.5 m). Pure screenshot-driven ALAS/SRC state machine (zero time.sleep):
        1. Dismounts on arrival, checks the interact column for `建造` / `修复` (if absent even
           after a short nudge, the facility is already built -> DONE).
        2. Opens the `建造增效设施` parchment card and waits for the bottom `建造` action pill
           to finish fading in.
        3. Verifies header is `建造增效设施` (zero premium currency) and parses material ratio pills
           (`have/need`, incl. `万`/`k` suffixes): if any material is short (`have < need`) or the
           action text says `材料不足`, closes cleanly and returns `SKIP` without marking DONE.
        4. Clicks `建造`, waits for the build overlay/cutscene to return cleanly to `page_main`,
           and returns `DONE`.
        """
        logger.info(f'Collect facility at {stop}')
        if hasattr(self, 'ensure_on_foot'):
            self.ensure_on_foot()
        if hasattr(getattr(self, 'device', None), 'stuck_record_add'):
            decel_f = Timer(0.35, count=1).start()
            while not decel_f.reached():
                self.device.screenshot()
        sign_pos = None
        if stop.target is not None:
            mats = facility_materials(stop.target.plane, stop.target.object_id)
            if mats:
                logger.info(f'Facility {stop.target.object_id} Lv1 materials: {mats}')
            sign_pos = facility_sign_position(stop.target.plane, stop.target.object_id)

        fac_wait_s = (
            self.FACILITY_ROW_WAIT if hasattr(getattr(self, 'device', None), 'stuck_record_add') else 2.5
        )
        wait_timer = Timer(fac_wait_s, count=3).start()
        retap_timer = Timer(self.COLLECT_RETAP)
        tapped = 0
        ever_saw_build = False
        saw_enemy_tag = False
        cleared_aggro = False
        opened_card = False
        sign_probed = False
        nudged = False
        climbed = False
        already_built = False

        for _ in self.loop(timeout=65):
            if not self.is_in_main():
                opened_card = True
                break
            build_btn = None
            for res in OCR_EGG_PROMPT.detect_and_ocr(self.device.image):
                txt = res.ocr_text.replace(' ', '')
                if has_any_word(txt, '建造', '修复') and len(txt) <= 8:
                    build_btn = res.button
                    break
                if has_any_word(txt, '管理', '升级', '收取', '派驻', '派遣', '增效', '効率アップ') and len(txt) <= 8:
                    already_built = True
                if 'Lv.' in txt or 'Lv' in txt:
                    saw_enemy_tag = True
            if build_btn is not None:
                ever_saw_build = True
                if tapped and not retap_timer.reached():
                    continue
                if tapped >= self.COLLECT_TAPS:
                    logger.warning(f'Facility at {stop}: 建造 interact row stays after {tapped} taps')
                    return FAILED
                self.device.click(build_btn)
                tapped += 1
                retap_timer.reset()
                # Reset wait_timer so the ~1.3-2.5s camera pan into `建造增效设施` never times out early!
                wait_timer = Timer(4.2, count=4).start()
                continue
            if wait_timer.reached():
                if already_built and not ever_saw_build:
                    logger.info(f'Facility at {stop}: already built (management row shown)')
                    return DONE
                if (
                    not sign_probed
                    and not ever_saw_build
                    and sign_pos is not None
                    and hasattr(self, 'goto')
                ):
                    sign_probed = True
                    here = getattr(getattr(self, 'minimap', None), 'position', None)
                    if here is not None and math.dist(here, sign_pos) > 1.0:
                        from tasks.map.control.waypoint import Waypoint
                        logger.info(f'Facility at {stop}: stepping onto signboard {sign_pos}')
                        self._nudge_goto(
                            Waypoint(tuple(sign_pos), threshold=1.0, speed='walk', timeout=6.0), stop=stop
                        )
                        wait_timer = Timer(3.6, count=4).start()
                        continue
                if not nudged and hasattr(self, 'goto'):
                    nudged = True
                    here = getattr(getattr(self, 'minimap', None), 'position', None)
                    if here is not None and 1.4 < math.dist(here, stop.position) <= 6.5:
                        from tasks.map.control.waypoint import Waypoint
                        logger.info(f'Facility at {stop}: nudging {math.dist(here, stop.position):.1f}m closer')
                        self._nudge_goto(
                            Waypoint(tuple(stop.position), threshold=1.3, speed='walk', timeout=6.0), stop=stop
                        )
                        wait_timer = Timer(3.2, count=3).start()
                        continue
                if (
                    not cleared_aggro
                    and saw_enemy_tag
                    and not ever_saw_build
                    and hasattr(self, 'field_fight')
                ):
                    cleared_aggro = True
                    if hasattr(self, 'field_special_kibo') and self.field_special_kibo() is not None:
                        logger.warning(f'Facility at {stop}: special/shiny kibo nearby, skipping with zero attacks')
                        return SKIP
                    logger.info(f'Facility at {stop}: clearing aggroed nearby mob suppressing 建造 prompt')
                    if self.field_fight(timeout=45, provoke=False, shiny_action='abort') == 'unproven':
                        return SKIP
                    if sign_pos is not None and hasattr(self, 'goto'):
                        from tasks.map.control.waypoint import Waypoint
                        self._nudge_goto(
                            Waypoint(tuple(sign_pos), threshold=1.0, speed='walk', timeout=6.0), stop=stop
                        )
                    wait_timer = Timer(3.6, count=4).start()
                    continue
                if (
                    not climbed
                    and (self._target_above_ground(stop) > 2.0 or self._target_has_lower_ground(stop))
                    and hasattr(self, 'nav_fly_allowed')
                    and self.nav_fly_allowed()
                    and hasattr(self, '_goto_fly')
                ):
                    climbed = True
                    nudged = False
                    sign_probed = False
                    logger.info(f'Facility at {stop}: no 建造 row on lower ground, climbing onto upper cliff plateau')
                    self._climb_to_upper_platform(stop, threshold=2.0)
                    if hasattr(self, 'ensure_on_foot'):
                        self.ensure_on_foot()
                    wait_timer = Timer(fac_wait_s, count=3).start()
                    continue
                break

        if not opened_card and self.is_in_main():
            if tapped > 0 or ever_saw_build:
                logger.warning(f'Facility at {stop}: saw/tapped 建造 ({tapped}x) without opening card, FAILED')
                return FAILED
            here = getattr(getattr(self, 'minimap', None), 'position', None)
            ref_pt = sign_pos if sign_pos is not None else stop.position
            if here is not None and min(math.dist(here, stop.position), math.dist(here, ref_pt)) > 5.0:
                logger.warning(
                    f'Facility at {stop}: no 建造 row while still {math.dist(here, stop.position):.1f}m away, FAILED'
                )
                return FAILED
            logger.info(f'Facility at {stop}: no 建造 prompt at site, already built')
            return DONE

        # Inside the `建造增效设施` overlay: wait for fade-in, verify materials, click `建造`, wait for completion
        build_taps = 0
        build_click_timer = Timer(2.5)
        card_wait = Timer(4.5, count=5).start()
        settled_card = False
        insufficient = False

        for _ in self.loop(timeout=24):
            if self.is_in_main():
                break
            title_txt = OCR_FACILITY_TITLE.ocr_single_line(self.device.image).replace(' ', '')
            action_txt = OCR_FACILITY_ACTION.ocr_single_line(self.device.image).replace(' ', '')

            # Reject any unexpected dialog mentioning premium currency
            if has_any_word(f'{title_txt} {action_txt}', '秘虹晶', '购买', '抽取', '放生'):
                logger.warning(f'Facility at {stop}: unexpected dialog ({title_txt!r} / {action_txt!r}), aborting')
                self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=0.8)
                return FAILED

            if '不足' in action_txt:
                logger.info(f'Facility at {stop}: insufficient materials ({action_txt!r}), skipping')
                insufficient = True
                break

            # {0}（已建造）, JP {0}（建設済み）
            if has_any_word(title_txt, '已建造', '建設済み'):
                logger.info(f'Facility at {stop}: build confirmed ({title_txt!r})')
                if build_taps == 0:
                    build_taps = 1
                break

            is_facility_card = (
                has_any_word(title_txt, '建造', '增效', '効率アップ')
                and has_any_word(action_txt, '建造', '修复')
            )
            if is_facility_card:
                if not settled_card:
                    # Wait one extra screenshot after action pill appears so material ratio text finishes fading in
                    settled_card = True
                    continue
                cost_lines = [r.ocr_text for r in OCR_FACILITY_COSTS.detect_and_ocr(self.device.image)]
                ratios = parse_facility_cost_ratios(cost_lines)
                short = [(h, n) for h, n in ratios if h < n]
                if short:
                    logger.info(f'Facility at {stop}: material shortage {short} (all={ratios}), skipping')
                    insufficient = True
                    break
                if build_taps < 2 and (build_taps == 0 or build_click_timer.reached()):
                    build_taps += 1
                    logger.info(
                        f'Facility at {stop}: building ({title_txt}, costs={ratios}, tap #{build_taps})'
                    )
                    self.device.click(FACILITY_BUILD_BUTTON)
                    build_click_timer.reset()
                    card_wait = Timer(8.0, count=8).start()
                elif build_taps >= 2 and build_click_timer.reached():
                    break
                continue

            # Build cutscene / reward toast / post-build screen: dismiss once build was clicked
            if build_taps > 0:
                if self.ui_additional():
                    continue
                if card_wait.reached():
                    break
            elif card_wait.reached():
                logger.warning(f'Facility at {stop}: build card did not settle ({title_txt!r} / {action_txt!r})')
                break

        if insufficient:
            if stop.target is not None:
                short_map = getattr(self, '_facility_short_items', None)
                if short_map is None:
                    short_map = {}
                    self._facility_short_items = short_map
                for item_id, need_cnt in facility_materials(stop.target.plane, stop.target.object_id):
                    short_map[item_id] = short_map.get(item_id, 0) + int(need_cnt)
            self.close_overlay_to_main(timeout=self.OVERLAY_CLOSE_TIMEOUT, settle=0.8)
            return SKIP

        if not self.is_in_main() and not self.close_overlay_to_main(
            timeout=max(self.BOOK_CLOSE_TIMEOUT, 20.0),
            settle=1.0,
        ):
            logger.warning(f'Facility at {stop}: build overlay/cutscene did not return to page_main')
            return FAILED

        if build_taps > 0:
            self.collected_counts['facility'] += 1
            return DONE
        return FAILED

    def farm_missing_facility_materials(
        self,
        plane: int,
        record: RouteRecord,
        limit: Optional[Timer] = None,
        max_minutes: float = 12.0,
    ) -> Dict[str, int]:
        """
        Closed-loop material farming for skipped `建造增效设施`:
        Maps missing facility material `item_id`s (`软木/硬木/尘石/坚岩/纤维/风铜矿/闪锡矿/镜铁矿/空铁矿`)
        to their exact `GatherItem`s, farms them via `Gather.gather_needs()`, and clears `'skipped'`
        cooldowns on open facilities of `plane` so they can be built immediately.
        """
        from tasks.gather.gather import Gather
        from tasks.gather.keywords import GatherItem

        short_map = dict(getattr(self, '_facility_short_items', None) or {})
        self._facility_short_items = {}
        if not short_map:
            return {}

        by_item = {getattr(g, 'item', None): g for g in GatherItem.instances.values()}
        needs = {}
        gather_planes = []
        for item_id, qty in short_map.items():
            g_item = by_item.get(int(item_id))
            if g_item is None:
                continue
            needs[g_item] = max(int(qty), 25)
            for g_plane, _cnt in getattr(g_item, 'planes', ()):
                if g_plane not in gather_planes:
                    gather_planes.append(int(g_plane))
        if not needs:
            return {}
        if plane in gather_planes:
            gather_planes = [plane] + [p for p in gather_planes if p != plane]

        rem_s = max_minutes * 60.0
        if limit is not None:
            rem_s = min(rem_s, max(60.0, float(limit.limit) - float(limit.current_time())))
        ga = Gather(self.config, device=self.device)
        ga.gather_amounts = {}
        ga.gather_unreachable = set()
        logger.info(
            f'WorldCollectibles: farming missing facility materials '
            f'{ {g.cn: n for g, n in needs.items()} } on planes={gather_planes}'
        )
        ga.gather_needs(needs, gather_planes or [plane], record, TurnLimit(self.config, rem_s).start())

        for ft in facility_targets(plane):
            entry = record.entries.get(ft.key)
            if entry and entry.get('status') in ('skipped', 'failed'):
                record.entries.pop(ft.key, None)
        return {g.cn: v for g, v in ga.gather_amounts.items()}

    def _should_catch_explore_boss(self, boss) -> tuple[bool, int]:
        """
        Decide whether `collect_boss()` should weaken-and-catch `boss` instead of defeating it,
        based on `WorldExplore.BossAction` (`'catch_missing'` default | `'catch_all'` | `'kill_only'`)
        and `WorldExplore.BossCardReserve`.
        """
        we_cfg = getattr(self.config, 'WorldExplore', None)
        action = str(getattr(we_cfg, 'BossAction', 'catch_missing') or 'catch_missing')
        reserve = int(getattr(we_cfg, 'BossCardReserve', 5) if we_cfg is not None else 5)
        if action == 'kill_only' or boss is None or not is_boss_catchable(boss):
            return False, reserve
        if action == 'catch_all':
            return True, reserve
        # 'catch_missing': catch if species is not yet recorded in user's CodexRecord
        try:
            from tasks.codex.record import CodexRecord
            codex = CodexRecord.for_config(self.config)
            if codex.known and codex.has(boss.pet):
                return False, reserve
        except Exception:
            pass
        return True, reserve

    def collect_boss(self, stop) -> str:
        """
        Capture or defeat an open-world Boss / Elite (`强敌挑战` / `头目挑战`, explore.json exploreType=3 & 8)
        for first-kill exploration credit (plus regional `星结奇波` credit when caught) and reliably
        harvest its spawned `50103` Golden First-Kill Chest.

        Strictly enforces the 40 m 异色/星彩/珍迹/特殊 zero-attack guard (`field_special_kibo` +
        `boss` name OCR check inside `boss_weaken_and_catch` / `field_fight(shiny_action='abort')`).
        """
        from tasks.codex.record import CodexRecord
        from tasks.map.control.waypoint import Waypoint
        from tasks.world.keywords import WorldBoss

        boss_id = stop.target.ref if stop.target is not None else 0
        boss = WorldBoss.instances.get(int(boss_id)) if boss_id else None
        label = f'{boss.cn} ({boss.id})' if boss is not None else str(stop)
        if self.field_must_leave(boss=boss):
            self.field_unproven_log(f'头目 {label}', f'Boss {label}')
            return SKIP
        want_catch, card_reserve = self._should_catch_explore_boss(boss)
        if want_catch and getattr(self, '_boss_card_unreadable', False):
            return SKIP
        if getattr(self, '_boss_cards_below_reserve', False) or getattr(self, '_kibo_box_full', False):
            want_catch = False
        logger.info(f'Collect world boss: {label} (catch={want_catch}, reserve={card_reserve})')

        if hasattr(self, 'ensure_on_foot'):
            self.ensure_on_foot()
        if hasattr(self, 'field_special_kibo') and self.field_special_kibo() is not None:
            logger.warning(f'WorldBoss {label}: special/shiny kibo nearby, aborting with zero attacks')
            return SKIP

        def _try_boss_pedestal_trigger() -> bool:
            """Trigger `幻域挑战` pedestal (`幻域兽·柯瑞夏` / `阿玛尔蒂亚` / `森彩灵蝶`) if present (zero stamina)."""
            from tasks.explore.minigames.runner import find_safe_interact_row

            wait_t = Timer(2.2, count=3).start()
            for _ in self.loop(timeout=5.0):
                if not self.is_in_main():
                    self.close_overlay_to_main(timeout=6.0, settle=0.6)
                    return True
                hit = find_safe_interact_row(self.device.image, keywords=('幻域', '开启挑战', '挑战'))
                if hit is not None:
                    txt, btn = hit
                    logger.info(f'WorldBoss {label}: triggering realm pedestal {txt!r}')
                    self.device.click(btn)
                    settle_t = Timer(1.5, count=3).start()
                    for _ in self.loop(timeout=5.0):
                        if settle_t.reached():
                            break
                    if not self.is_in_main():
                        from assets.base.popup.asset import POPUP_CONFIRM
                        from tasks.explore.minigames.runner import FORBIDDEN_DIALOG_WORDS, OCR_MG_DIALOG

                        rows = OCR_MG_DIALOG.detect_and_ocr(self.device.image)
                        joined = ' '.join(r.ocr_text for r in rows)
                        if has_any_word(joined, *FORBIDDEN_DIALOG_WORDS, '原初之流', '原初の潮', '不足'):
                            self.close_overlay_to_main(timeout=6.0, settle=0.6)
                            return False
                        if not (hasattr(self, 'appear_then_click') and self.appear_then_click(POPUP_CONFIRM)):
                            for r in rows:
                                rtxt = str(r.ocr_text or '').replace(' ', '')
                                if row_word(rtxt, ('开启挑战', '开始挑战', '确认', '确定', '挑战')):
                                    self.device.click(r.button)
                                    break
                        settle_2 = Timer(1.5, count=3).start()
                        for _ in self.loop(timeout=5.0):
                            if settle_2.reached():
                                break
                    return True
                if wait_t.reached():
                    break
            return False

        def _heal_at_nearest_star_node(plane_id: int) -> None:
            """Teleport to the nearest unlocked `star_node` (`星脉节点`) and step inside its pillar aura to 100% HP."""
            if not hasattr(self, 'world_teleports') or not hasattr(self, 'teleport'):
                return
            star_nodes = [tp for tp in self.world_teleports(plane_id) if getattr(tp, 'kind', '') == 'star_node']
            if not star_nodes:
                return
            real_pillars = [
                tp
                for tp in star_nodes
                if getattr(tp, 'position', None)
                and getattr(tp, 'landing', None)
                and math.dist(tp.position, tp.landing) <= 35.0
            ]
            pool = real_pillars or star_nodes
            tp = min(pool, key=lambda t: math.dist(t.landing, stop.position))
            logger.info(f'WorldBoss {label}: low HP retreat, healing party to 100% at {tp.cn}')
            if self.teleport(tp):
                if hasattr(self, 'map_init'):
                    self.map_init(tp.arrival_plane, tp.landing)
                pillar_pos = getattr(tp, 'position', None)
                already_full = False
                if hasattr(self, 'hp_ratio') and hasattr(self, 'team_side_hp'):
                    act_hp = self.hp_ratio() if (not hasattr(self, 'is_hp_bar') or self.is_hp_bar()) else 1.0
                    sides_hp = self.team_side_hp()
                    already_full = bool(
                        act_hp is not None
                        and act_hp >= 0.96
                        and all(sh is not None and sh >= 0.96 for sh in sides_hp)
                    )
                walked_to_pillar = False
                if (
                    not already_full
                    and pillar_pos
                    and getattr(tp, 'landing', None)
                    and math.dist(pillar_pos, tp.landing) <= 35.0
                    and hasattr(self, 'goto_no_chest_detour')
                ):
                    prev_fly = getattr(self, 'NAV_FLY', True)
                    self.NAV_FLY = False
                    try:
                        if hasattr(self, '_nudge_goto') and math.dist(pillar_pos, tp.landing) <= 16.0:
                            self._nudge_goto(Waypoint(tuple(pillar_pos), threshold=3.2, speed='run', timeout=8.0))
                        else:
                            self.goto_no_chest_detour(
                                Waypoint(tuple(pillar_pos), threshold=3.2, speed='run', timeout=10.0)
                            )
                        walked_to_pillar = True
                    finally:
                        self.NAV_FLY = prev_fly
                    if hasattr(self, 'loop') and hasattr(self, 'hp_ratio') and hasattr(self, 'team_side_hp'):
                        heal_t = Timer(3.5, count=5).start()
                        for _ in self.loop(timeout=5.0):
                            act_hp = self.hp_ratio() if (not hasattr(self, 'is_hp_bar') or self.is_hp_bar()) else 1.0
                            sides_hp = self.team_side_hp()
                            if (
                                act_hp is not None
                                and act_hp >= 0.96
                                and all(sh is not None and sh >= 0.96 for sh in sides_hp)
                            ):
                                break
                            if heal_t.reached():
                                break
                    # Step back onto the open-sky `tp.landing` pad so takeoff is never trapped inside the pillar shrine
                    if walked_to_pillar and hasattr(self, '_nudge_goto') and getattr(tp, 'landing', None):
                        prev_fly = getattr(self, 'NAV_FLY', True)
                        self.NAV_FLY = False
                        try:
                            self._nudge_goto(Waypoint(tuple(tp.landing), threshold=2.0, speed='run', timeout=6.0))
                        finally:
                            self.NAV_FLY = prev_fly
                all_tps = [t for t in self.world_teleports(plane_id) if getattr(t, 'landing', None)]
                if all_tps:
                    near_tp = min(all_tps, key=lambda t: math.dist(t.landing, stop.position))
                    cur_pos = getattr(tp, 'landing', None) or pillar_pos
                    if (
                        near_tp is not tp
                        and cur_pos is not None
                        and math.dist(near_tp.landing, stop.position) + 80.0 < math.dist(cur_pos, stop.position)
                    ):
                        logger.info(f'WorldBoss {label}: party healed, fast-traveling closer via {near_tp.cn}')
                        if self.teleport(near_tp) and hasattr(self, 'map_init'):
                            self.map_init(near_tp.arrival_plane, near_tp.landing)

        def _engage_once() -> str:
            """Run one weaken-and-catch (or pure fight) engagement (`'win'|'caught'|'none'|'retreat'|'shiny'`)."""
            nonlocal want_catch
            if not want_catch:
                return self.field_fight(timeout=420, provoke=True, boss=boss, shiny_action='abort')
            follower_was_out = False
            if hasattr(self, 'follower_state') and hasattr(self, 'follower_set'):
                if hasattr(self.device, 'screenshot'):
                    self.device.screenshot()
                if self.follower_state() == 'out':
                    follower_was_out = True
            try:
                outcome = self.boss_weaken_and_catch(
                    boss,
                    card='boss',
                    reserve=card_reserve,
                    max_throws=5,
                    shiny_action='abort',
                )
                if outcome.status == 'caught':
                    try:
                        codex = CodexRecord.for_config(self.config)
                        codex.add(outcome.caught_kibo or boss.pet)
                        codex.save()
                        self.config.KiboCaughtToday.add()
                        self.config.KiboCaughtWeek.add()
                    except Exception:
                        pass
                    return 'caught'
                if outcome.status == 'died':
                    return 'win'
                if outcome.status in ('shiny', 'avoid'):
                    return 'shiny'
                if outcome.status in ('none', 'retreat', 'timeout'):
                    return outcome.status
                if outcome.status == 'card_unreadable':
                    self._boss_card_unreadable = True
                    return outcome.status
                if outcome.status == 'no_boss_cards':
                    self._boss_cards_below_reserve = True
                    want_catch = False
                elif outcome.status == 'box_full':
                    self._kibo_box_full = True
                    want_catch = False
                # Out of purple/gold boss cards above reserve, box full, or escaped: finish defeating cleanly
                logger.info(f'WorldBoss {label}: catch outcome={outcome.status!r}, finishing boss via combat')
                return self.field_fight(timeout=420, provoke=True, boss=boss, shiny_action='abort')
            finally:
                if follower_was_out and self.is_in_main():
                    self.follower_set(True)

        _try_boss_pedestal_trigger()
        if (
            stop.target is not None
            and isinstance(getattr(getattr(self, 'device', None), 'image', None), np.ndarray)
            and hasattr(self, 'is_hp_bar')
            and hasattr(self, 'hp_ratio')
            and hasattr(self, 'team_side_hp')
            and self.is_in_main()
            and self.is_hp_bar()
        ):
            pre_hp = self.hp_ratio()
            pre_sides = self.team_side_hp()
            if (pre_hp is not None and pre_hp < 0.65) or any(sh is None or sh < 0.65 for sh in pre_sides):
                logger.info(
                    f'WorldBoss {label}: pre-fight team HP low (active={pre_hp}, sides={pre_sides}), '
                    f'healing at Star-vein node before engaging'
                )
                _heal_at_nearest_star_node(stop.target.plane)
                if hasattr(self, 'goto_no_chest_detour'):
                    self.goto_no_chest_detour(
                        Waypoint(tuple(stop.position), threshold=3.5, height=stop.target.height, timeout=165.0)
                    )
                    if hasattr(self, 'ensure_on_foot'):
                        self.ensure_on_foot()
                    _try_boss_pedestal_trigger()
        res = _engage_once()
        if res == 'none':
            # Outside aggro radius, pedestal-triggered `幻域兽`, or below high-peak boss (`火岩卫` y=304.5):
            here = getattr(getattr(self, 'minimap', None), 'position', None)
            stop_h = stop.target.height if stop.target is not None else None
            if self._target_has_lower_ground(stop) and hasattr(self, '_goto_fly') and self.nav_fly_allowed():
                logger.info(f'WorldBoss {label}: no aggro on lower slope, climbing onto upper arena (y={stop_h})')
                self._climb_to_upper_platform(stop, threshold=4.5)
            elif here is not None and math.dist(here, stop.position) > 3.5 and hasattr(self, 'goto'):
                logger.info(f'WorldBoss {label}: no aggro at {math.dist(here, stop.position):.1f}m, stepping closer')
                self.goto_no_chest_detour(Waypoint(tuple(stop.position), threshold=2.8, height=stop_h, timeout=65.0))
            _try_boss_pedestal_trigger()
            if hasattr(self, 'field_special_kibo') and self.field_special_kibo() is not None:
                logger.warning(f'WorldBoss {label}: special/shiny kibo nearby after step-in, aborting')
                return SKIP
            res = _engage_once()

        if res == 'retreat' and stop.target is not None:
            want_catch = False
            _heal_at_nearest_star_node(stop.target.plane)
            if hasattr(self, 'goto_no_chest_detour') and hasattr(self, 'world_teleports'):
                logger.info(f'WorldBoss {label}: party healed to 100%, flying back for full-HP retry')
                self.goto_no_chest_detour(
                    Waypoint(tuple(stop.position), threshold=3.5, height=stop.target.height, timeout=165.0)
                )
                _try_boss_pedestal_trigger()
                if hasattr(self, 'field_special_kibo') and self.field_special_kibo() is not None:
                    logger.warning(f'WorldBoss {label}: special/shiny kibo nearby on retry, aborting')
                    return SKIP
                res = _engage_once()
                if res == 'retreat':
                    _heal_at_nearest_star_node(stop.target.plane)
                    return FAILED
            else:
                return FAILED
        if res == 'card_unreadable':
            return SKIP
        if res in ('shiny', 'avoid'):
            logger.warning(f'WorldBoss {label}: aborted safely ({res}), never attacking special/wild kibo')
            return SKIP
        chest_anchor = tuple(stop.position)
        if stop.target is not None:
            for ct in boss_chest_targets(stop.target.plane):
                if ct.ref == boss_id:
                    chest_anchor = tuple(ct.position)
                    break
        if res == 'none':
            # If the boss was already defeated in an earlier session while its Golden First-Kill Chest (`50103`,
            # `'开启宝箱'`) remained unopened in the arena (e.g. `暗夜守望者` at `(-138.5, 1313.1)`), claim the chest
            # before deciding whether the boss is story-gated or missing!
            unclaimed = self.harvest_nearby_chests(
                anchor_pos=chest_anchor,
                max_chests=2,
                radius=25.0,
                look_around=True,
            )
            if unclaimed > 0:
                if self._active_route_record is not None and stop.target is not None:
                    for ct in boss_chest_targets(stop.target.plane):
                        if ct.ref == boss_id:
                            self._active_route_record.done(ct)
                self.collected_counts['boss'] += 1
                logger.info(
                    f'WorldBoss {label}: already defeated earlier, claimed {unclaimed} remaining first-kill chest(s)!'
                )
                return DONE
            if stop.target is not None and stop.target.appear:
                logger.info(f'WorldBoss {label}: not there, may still wait for the main story ({stop.target.appear})')
                return SKIP
        if res not in ('win', 'caught'):
            logger.warning(f'WorldBoss {label}: fight did not complete (result={res!r})')
            return FAILED

        # Wait 1.2s for the boss death/capture animation to spawn `spawner=50103 金质宝箱`, then harvest cleanly
        fight_end_pos = getattr(getattr(self, 'minimap', None), 'position', None)
        spawn_wait = Timer(1.2, count=2).start()
        for _ in self.loop(timeout=4.0):
            if spawn_wait.reached():
                break
        opened = self.harvest_nearby_chests(
            anchor_pos=chest_anchor,
            max_chests=2,
            radius=25.0,
            look_around=True,
        )
        after_boss = getattr(getattr(self, 'minimap', None), 'position', None)
        if (
            opened == 0
            and fight_end_pos is not None
            and 16.0 < math.dist(fight_end_pos, chest_anchor) <= 55.0
            and (after_boss is None or math.dist(after_boss, chest_anchor) <= 55.0)
        ):
            if hasattr(self, 'field_special_kibo') and self.field_special_kibo() is not None:
                logger.warning(f'WorldBoss {label}: special/shiny kibo nearby after arena return, aborting')
                return SKIP
            if (
                after_boss is not None
                and math.dist(after_boss, chest_anchor) > 12.0
                and hasattr(self, 'goto_no_chest_detour')
            ):
                self.goto_no_chest_detour(Waypoint(chest_anchor, threshold=4.5, timeout=20.0))
            logger.info(
                f'WorldBoss {label}: fight ended {math.dist(fight_end_pos, chest_anchor):.1f}m from arena '
                f'with 0 chests opened -> verifying / re-engaging boss at arena center'
            )
            retry_res = _engage_once()
            if retry_res in ('shiny', 'avoid'):
                return SKIP
            if retry_res not in ('win', 'caught', 'none'):
                logger.warning(f'WorldBoss {label}: post-drift arena re-engagement failed (result={retry_res!r})')
                return FAILED
            if retry_res in ('win', 'caught'):
                res = retry_res
                spawn_wait_2 = Timer(1.2, count=2).start()
                for _ in self.loop(timeout=4.0):
                    if spawn_wait_2.reached():
                        break
                opened = self.harvest_nearby_chests(
                    anchor_pos=chest_anchor,
                    max_chests=2,
                    radius=25.0,
                    look_around=True,
                )
                after_boss = getattr(getattr(self, 'minimap', None), 'position', None)
        if opened == 0 and after_boss is not None and math.dist(after_boss, chest_anchor) > 25.0:
            logger.warning(
                f'WorldBoss {label}: ended {math.dist(after_boss, chest_anchor):.1f}m from arena '
                f'with 0 chests opened (likely revived after wipe), marking FAILED'
            )
            return FAILED
        if (
            opened == 0
            and getattr(self.device, 'image', None) is not None
            and boss_bar(self.device.image) is not None
        ):
            logger.warning(f'WorldBoss {label}: boss HP bar still active with 0 chests opened, marking FAILED')
            return FAILED
        if opened > 0 and self._active_route_record is not None and stop.target is not None:
            for ct in boss_chest_targets(stop.target.plane):
                if ct.ref == boss_id:
                    self._active_route_record.done(ct)

        self.collected_counts['boss'] += 1
        logger.info(f'WorldBoss {label}: {res} and credited (first-kill chest opened={opened})!')
        return DONE

    def route_start(self, teleport, stop, trapped=False):
        staged = self._archway_stage_stop(stop, plane_hint=getattr(teleport, 'arrival_plane', 0))
        if staged is not None:
            return super().route_start(teleport, staged[0], trapped=trapped)
        return super().route_start(teleport, stop, trapped=trapped)

    def route_walk(self, via, stop, threshold=None, height=None):
        """
        Precision aerial approach for cliff-lip & pinnacle Scenic Photo Points (and archway Astraxioms):
        - When a cliff-lip scenic point has a flat inland upper plateau (`_find_inland_upper_pad`, e.g.
          `400305` and `400339`), flies directly onto the safe inland plateau (`threshold=2.0`) first and
          walks 2.5 m onto `stop.position` so dismount carry never falls off the sheer cliff lip.
        - When an isolated spire/pillar scenic point has no wide inland plateau (e.g. `日渡塔 400341` at
          `y=335.3m`), flies directly to `threshold=0.95` with `end=True` instead of splitting into a
          `3.0 m` pre-waypoint that would dismount off the pinnacle edge.
        """
        staged = self._archway_stage_stop(stop)
        if staged is not None:
            return super().route_walk(via, staged[0], threshold=threshold, height=staged[0].target.height)
        if getattr(self, '_collect_aerial_pass', False) and getattr(stop, 'kind', '') in ('scenic', 'wumi'):
            from tasks.map.control.waypoint import Waypoint
            from tasks.map.route.planner import RouteStop

            is_scenic = getattr(stop, 'kind', '') == 'scenic'
            inland_pad = self._find_inland_upper_pad(stop) if is_scenic else None
            if inland_pad is not None:
                pad_xy, pad_y = inland_pad
                logger.info(
                    f'Scenic aerial approach for {stop}: flying to inland upper plateau '
                    f'({pad_xy[0]:.1f}, {pad_xy[1]:.1f}, y={pad_y:.1f}m) first'
                )
                pad_res = super().route_walk(via, RouteStop(position=pad_xy, kind='via'), threshold=1.5, height=pad_y)
                if pad_res == 'arrive':
                    if hasattr(self, 'ensure_on_foot'):
                        self.ensure_on_foot()
                    self._walk_upper_plateau(stop, threshold=0.95, timeout=9.0)
                return pad_res
            if (
                not via
                and (
                    self._target_above_ground(stop) > (2.2 if not is_scenic else 3.0)
                    or (is_scenic and self._target_has_lower_ground(stop))
                )
                and hasattr(self, '_goto_fly')
                and hasattr(self, 'nav_fly_allowed')
                and self.nav_fly_allowed()
            ):
                stop_h = height
                if stop_h is None and stop.target is not None:
                    stop_h = stop.target.height or None
                fly_res = self._goto_fly(Waypoint(tuple(stop.position), threshold=0.95, height=stop_h), end=True)
                if fly_res == ['arrive']:
                    return 'arrive'
        return super().route_walk(via, stop, threshold=threshold, height=height)

    def _notify_scanning_stop(self, stop) -> None:
        tgt = getattr(stop, 'target', None)
        if tgt is None:
            return
        pid = int(getattr(tgt, 'plane', 0) or 0)
        rid = int(getattr(tgt, 'region', 0) or 0)
        kind = str(getattr(tgt, 'kind', '') or getattr(stop, 'kind', '') or '')
        if not pid:
            return
        sig = (pid, rid, kind)
        if getattr(self, '_last_live_scan_sig', None) == sig:
            return
        self._last_live_scan_sig = sig
        try:
            from tasks.explore.region_plan import update_live_scanning_region

            update_live_scanning_region(
                getattr(self, 'config', None),
                getattr(self, '_active_route_record', None),
                plane=pid,
                region_id=rid,
                category=kind,
            )
        except Exception as e:
            logger.debug(f'WorldCollectibles: live scan region update skipped: {e}')

    def collect_stop(self, stop) -> str:
        """
        Dispatch a route stop to its category-specific collectible handler.
        """
        self._notify_scanning_stop(stop)
        kind = stop.target.kind if stop.target is not None else stop.kind
        if kind == 'astraxiom':
            return self.collect_astraxiom(stop)
        if kind == 'wumi':
            return self.collect_wumi(stop)
        if kind == 'readable':
            return self.collect_readable(stop)
        if kind == 'scenic':
            return self.collect_scenic(stop)
        if kind == 'facility':
            return self.collect_facility(stop)
        if kind == 'boss':
            return self.collect_boss(stop)
        if kind == 'kibo_egg':
            return self.collect_kibo_egg(stop)
        if kind in PUZZLE_OBJECT_KINDS or kind == 'puzzle':
            return self.collect_puzzle(stop)
        if kind == 'chest':
            result = self.chest_open(stop)
            if result == DONE:
                self.collected_counts['chest'] += 1
            return result
        if kind == 'minigame':
            from tasks.explore.minigames.runner import WorldMinigames
            mg = getattr(self, '_minigame_runner', None)
            if mg is None:
                mg = WorldMinigames(config=self.config, device=self.device)
                self._minigame_runner = mg
            result = mg.collect_minigame(stop)
            if result == DONE:
                self.collected_counts['minigame'] = self.collected_counts.get('minigame', 0) + 1
            return result
        logger.warning(f'WorldCollectibles: unsupported stop kind {kind!r} at {stop}')
        return SKIP

    def explore_progress_summary(self, plane, record, base_exp: int = 0) -> ExploreProgress:
        """
        Regional collectible & exploration milestone progress for `plane`, accounting for this
        account's currently closed `WorldGate`s.
        """
        pid = MapPlane.find(plane).id
        return explore_progress_summary(pid, record, gates=self.nav_gates_closed(pid), base_exp=base_exp)

    def bigmap_explore_level(self) -> Optional[int]:
        """
        Read the current plane's exploration level from the 探索度 badge on `page_bigmap`
        (right column above 世界地图, e.g. '探索度lv2' -> 2).

        Pages:
            in: page_bigmap
        """
        from assets.map.bigmap.asset import BIGMAP_EXPLORE

        if (
            hasattr(self, 'appear')
            and 'detect_and_ocr' not in OCR_BIGMAP_EXPLORE.__dict__
            and not self.appear(BIGMAP_EXPLORE)
        ):
            return None
        for result in OCR_BIGMAP_EXPLORE.detect_and_ocr(self.device.image):
            level = parse_explore_level(result.ocr_text)
            if level is not None:
                logger.attr('BigmapExploreLevel', level)
                return level
        return None

    def update_explore_dashboard(self, record, focus_text: str = '') -> dict:
        """
        Sync global open-world exploration harvest progress onto all 8 Overview dashboard cards
        (`ExploreOverall`, `ExploreChest`, `ExploreFacility`, `ExploreBoss`,
        `ExploreAstraxiom`, `ExploreWumi`, `ExploreScenic`, `ExplorePuzzle`),
        using authoritative official `探索度` totals whenever audited.
        """
        from tasks.explore.region_plan import sync_explore_dashboard

        return sync_explore_dashboard(getattr(self, 'config', None), record, focus_text=focus_text)

    def _region_options(self):
        cfg = getattr(getattr(self, 'config', None), 'WorldExplore', None)
        if cfg is None:
            return 'auto', None, True
        mode = getattr(cfg, 'RegionMode', 'auto') or 'auto'
        regions = getattr(cfg, 'Regions', None)
        auto_cont = bool(getattr(cfg, 'AutoContinue', True))
        return mode, regions, auto_cont

    def _safe_update_dashboard(self, record, focus_text: str = ''):
        try:
            return self.update_explore_dashboard(record, focus_text=focus_text)
        except TypeError:
            return self.update_explore_dashboard(record)

    def collect_plane(
        self,
        plane,
        record,
        categories=DEFAULT_CATEGORIES,
        limit=None,
        allow_flight=None,
        region_mode=None,
        regions=None,
    ):
        """
        Harvest configured collectible categories on `plane`, ordered by intelligent sub-region priority
        (`RegionMode='auto'` 收口优先) or explicit user sub-region selection (`RegionMode='custom'`).
        Plans a pure 3D aerial route (`walk=False, roads=False`) when 3D flight is enabled (with automatic
        mid-run downgrade to safe ground harvesting if flight turns out regionally locked or stamina-bound).
        """
        from tasks.explore.region_plan import (
            ExplorePanelStore,
            active_focus_text,
            build_region_plan,
            group_targets_by_decisions,
            log_region_plan,
        )

        plane_obj = MapPlane.find(plane)
        pid = plane_obj.id
        cats = normalize_categories(categories)
        cfg_mode, cfg_regions, _ = self._region_options()
        eff_mode = cfg_mode if region_mode is None else region_mode
        eff_regions = cfg_regions if regions is None else regions
        panel_store = ExplorePanelStore.for_config(getattr(self, 'config', None))

        teleports = self.world_teleports(pid)
        if not teleports:
            logger.warning(f'WorldCollectibles: no usable teleports on {plane_obj.cn}')
            return None

        def _run_pass(flying: bool):
            kw = {}
            if eff_mode != 'auto' or eff_regions is not None:
                kw = {'region_mode': eff_mode, 'regions': eff_regions}
            targets = self.collectible_targets(pid, record, categories=cats, allow_flight=flying, **kw)
            decisions = build_region_plan(
                pid, targets, panel_store=panel_store, region_mode=eff_mode, configured_regions=eff_regions
            )
            log_region_plan('Explore', pid, decisions, region_mode=eff_mode)
            focus = active_focus_text(pid, decisions)
            if not targets:
                self._safe_update_dashboard(record, focus_text=focus)
                return None
            self._safe_update_dashboard(record, focus_text=focus)
            score_fn = lambda leg: collectible_leg_value(leg, record)  # noqa: E731
            ordered_legs = []
            unreachable = []
            buckets = group_targets_by_decisions(pid, targets, decisions)
            if flying:
                # Split open-air vs covered (cave/indoor/overhang roof=True) targets within each selected
                # sub-region so routes execute strictly sub-region by sub-region without crossing borders.
                aerial_tps = self.world_open_sky_teleports(pid, teleports)
                walk_mesh = self.nav_walk(pid) if self._has_nav_context() else None
                mesh_obj = getattr(walk_mesh, 'mesh', None) if walk_mesh is not None else None

                def _is_covered_or_overhung(t) -> bool:
                    if self.nav_has_roof_above(pid, t.position, t.height):
                        return True
                    if mesh_obj is None or not getattr(t, 'height', None):
                        return False
                    th = float(t.height)
                    return any(
                        float(mesh_obj.height(tr, t.position)) > th + 5.0
                        for tr in mesh_obj.candidates(t.position, radius=2.2)
                    )

                for _dec, reg_targets in buckets:
                    open_air = [t for t in reg_targets if not _is_covered_or_overhung(t)]
                    covered = [t for t in reg_targets if _is_covered_or_overhung(t)]
                    if open_air:
                        p_open = plan_route(open_air, aerial_tps, plane=pid, walk=False, roads=False)
                        ordered_legs.extend(sorted(p_open.legs, key=score_fn, reverse=True))
                        unreachable.extend(p_open.unreachable)
                    if covered:
                        if walk_mesh is None:
                            walk_mesh = self.nav_walk(pid)
                        p_cov = plan_route(covered, teleports, walk=walk_mesh, plane=pid)
                        ordered_legs.extend(sorted(p_cov.legs, key=score_fn, reverse=True))
                        rescue_open = [
                            t for t in p_cov.unreachable if not self.nav_has_roof_above(pid, t.position, t.height)
                        ]
                        truly_unreach = [
                            t for t in p_cov.unreachable if self.nav_has_roof_above(pid, t.position, t.height)
                        ]
                        if rescue_open:
                            p_res = plan_route(rescue_open, aerial_tps, plane=pid, walk=False, roads=False)
                            ordered_legs.extend(sorted(p_res.legs, key=score_fn, reverse=True))
                            unreachable.extend(p_res.unreachable)
                        unreachable.extend(truly_unreach)
            else:
                walk_mesh = self.nav_walk(pid)
                for _dec, reg_targets in buckets:
                    p_reg = plan_route(reg_targets, teleports, walk=walk_mesh, plane=pid)
                    ordered_legs.extend(sorted(p_reg.legs, key=score_fn, reverse=True))
                    unreachable.extend(p_reg.unreachable)
            plan = RoutePlan(plane=pid, legs=ordered_legs, unreachable=unreachable)

            prev = self._collect_aerial_pass
            prev_rec = self._active_route_record
            prev_world_chests = self.WORLD_CHESTS
            self._collect_aerial_pass = flying
            self._active_route_record = record
            if self.WORLD_CHESTS and hasattr(record, 'filter'):
                all_plane_chests = select_targets(pid, categories=('chest',))
                if not record.filter(all_plane_chests):
                    self.WORLD_CHESTS = False
            try:
                def _enough():
                    if flying and (not self.nav_fly_plane_allowed(plane=pid)
                                   or self.nav_fly_has_stamina is True):
                        logger.info(f'WorldCollectibles aerial pass on {plane_obj.cn}: '
                                    f'flight unavailable, stopping aerial pass')
                        return True
                    return False

                return self.route_run(plan, self.collect_stop, record=record, deadline=limit, enough=_enough)
            finally:
                self._collect_aerial_pass = prev
                self._active_route_record = prev_rec
                self.WORLD_CHESTS = prev_world_chests

        use_flight = self.collectible_flight_enabled(pid) if allow_flight is None else bool(allow_flight)
        if use_flight:
            run = _run_pass(flying=True)
            if run is not None:
                logger.info(f'Collectibles on {plane_obj.cn} (3d-flight): {run}')
            # If flight turned out regionally locked or stamina-bound mid-run, fall back to safe ground pass
            if (run is not None
                    and getattr(run, 'aborted', None) == 'enough'
                    and (limit is None or not limit.reached())):
                run_ground = _run_pass(flying=False)
                if run_ground is not None:
                    logger.info(f'Collectibles on {plane_obj.cn} (ground fallback): {run_ground}')
                    self.update_explore_dashboard(record)
                    return run_ground
            self.update_explore_dashboard(record)
            return run

        run = _run_pass(flying=False)
        if run is not None:
            logger.info(f'Collectibles on {plane_obj.cn} (ground): {run}')
        self.update_explore_dashboard(record)
        return run

    def _run_options(self):
        """
        Read planes, categories, and time limit from `config.WorldExplore` when wired,
        falling back cleanly to `config.Explore` and defaults before config generation.
        """
        cfg = getattr(self.config, 'WorldExplore', None)
        if cfg is not None:
            planes = getattr(cfg, 'Planes', None) or COLLECTIBLE_PLANES
            categories = list(getattr(cfg, 'Categories', None) or DEFAULT_CATEGORIES)
            if getattr(cfg, 'IncludeChests', False) and 'chest' not in categories:
                categories.append('chest')
            minutes = getattr(cfg, 'TimeLimit', 30)
            return planes, normalize_categories(categories), minutes

        explore_cfg = getattr(self.config, 'Explore', None)
        planes = getattr(explore_cfg, 'Planes', None) or COLLECTIBLE_PLANES
        minutes = getattr(explore_cfg, 'TimeLimit', 30)
        return planes, DEFAULT_CATEGORIES, minutes

    def _challenges_only(self) -> bool:
        group = getattr(getattr(self, 'config', None), 'WorldExplore', None)
        return getattr(group, 'ChallengeOnly', False) is True

    def _minigame_mode(self) -> str:
        cfg = getattr(getattr(self, 'config', None), 'WorldExplore', None)
        mode = getattr(cfg, 'MinigameMode', 'after_pure') if cfg is not None else 'off'
        return mode if mode in ('after_pure', 'always', 'off') else 'after_pure'

    def has_remaining_targets(self, record, planes, categories, region_mode='auto', regions=None) -> bool:
        """Whether any active plane still has available (non-cooldown) targets in the configured region scope."""
        import time

        check_cats = list(categories)
        if self._minigame_mode() in ('after_pure', 'always') and 'minigame' not in check_cats:
            check_cats.append('minigame')
        stats = None
        if 'minigame' in check_cats and self._challenges_only():
            from tasks.explore.minigames.stats import MinigameStats

            name = getattr(self.config, 'config_name', None)
            if name:
                stats = MinigameStats.for_config(name)
        for plane in planes:
            pid = MapPlane.find(plane).id
            if pid not in COLLECTIBLE_PLANES:
                continue
            allow_fly = self.collectible_flight_enabled(pid)
            targets = self.collectible_targets(
                pid,
                record,
                categories=check_cats,
                allow_flight=allow_fly,
                region_mode=region_mode,
                regions=regions,
            )
            # A type resting until reset is not a reason to restart this
            # task every minute once the bonus activities are filtered out.
            now = time.time()
            if targets and (stats is None or any(
                    t.kind != 'minigame' or not stats.resting(t.spawner, now) for t in targets)):
                return True
        return False

    def _auto_calibrate_enabled(self) -> bool:
        cfg = getattr(getattr(self, 'config', None), 'WorldExplore', None)
        return bool(getattr(cfg, 'AutoCalibrate', True)) if cfg is not None else True

    def story_refresh(self, planes, categories, record):
        """
        Read where the main story stands if a boss still open waits for it: only StoryQuest saves it, a player who goes
        on with the story by hand would never get these bosses.

        Args:
            planes (Iterable[int]):
            categories (Iterable[str]):
            record (RouteRecord):

        Pages:
            in: Any
            out: page_main if it was read
        """
        if 'boss' not in categories:
            return
        waiting = [t.ref for plane in planes for t in (boss_targets(plane) if plane in (100000, 101000) else ())
                   if t.appear and record.available(t) and self.nav_condition(t.appear) is not True]
        if not waiting:
            return
        from tasks.story.story import StoryQuest
        logger.info(f'Bosses {waiting} wait for the main story, look how far it is')
        state = StoryQuest(config=self.config, device=self.device).story_state()
        logger.attr('MainStory', state)
        cached_property.pop(self, 'nav_story')

    @alasio_task('WorldExplore')
    def run(self):
        from tasks.explore.panel import (
            audit_plane_explore_panel,
            claim_explore_rewards,
            plane_needs_live_calibration,
            reconcile_from_panel_store,
            reconcile_route_record,
        )
        from tasks.explore.region_plan import (
            ExplorePanelStore,
            resolve_active_planes,
            update_live_scanning_region,
        )
        from tasks.explore.reset import consume_pending_region_reset

        self._boss_card_unreadable = False
        planes, categories, minutes = self._run_options()
        pure_categories = tuple(c for c in categories if c != 'minigame')
        core_categories = tuple(c for c in pure_categories if c != 'kibo_egg')
        has_egg_category = 'kibo_egg' in pure_categories
        mg_mode = self._minigame_mode()
        auto_calibrate = self._auto_calibrate_enabled()
        region_mode, regions, auto_continue = self._region_options()
        panel_store = ExplorePanelStore.for_config(self.config)
        active_planes = resolve_active_planes(
            planes,
            region_mode=region_mode,
            configured_regions=regions,
            allowed_planes=COLLECTIBLE_PLANES,
            panel_store=panel_store,
        )
        record = RouteRecord.for_config(self.config.config_name)
        record.player_level = known_player_level(self.config, default=0)

        # 1. Apply any user-queued sub-region reset (clears ResetRegions back to () automatically)
        reset_regs = consume_pending_region_reset(self.config, record, task_name='WorldExplore', scope='all')
        reset_planes = {pid for pid, _rid, _cn in reset_regs}

        # 2. Always reconcile against cached ExplorePanelStore upfront (<5 ms) so false-positive `done`s
        # from any previous slice are reopened even when the cached snapshot is <2h old!
        if auto_calibrate and panel_store is not None:
            reopened_cached = reconcile_from_panel_store(
                record, panel_store, planes=active_planes, reopen_done_min_age=4 * 3600.0
            )
            if reopened_cached:
                record.save()

        teleports = self.world_teleports_load()
        limit = TurnLimit(self.config, minutes * 60).start()
        for cat in ALL_EXPLORE_CATEGORIES:
            self.collected_counts[cat] = 0
        self.story_refresh(active_planes, categories, record)

        try:
            for plane in active_planes:
                if plane not in COLLECTIBLE_PLANES:
                    continue
                if limit.reached():
                    break
                if not self.bigmap_plane_set(plane):
                    logger.warning(f'WorldCollectibles: {MapPlane.find(plane).cn} is not reachable yet')
                    continue
                # Live in-game 探索度 audit when snapshot is missing/stale (>2h), when user reset a region on
                # this plane, OR when RouteRecord shows 0 open targets while panel_store still has <100%!
                if auto_calibrate and plane in (100000, 101000):
                    open_cnt = len(
                        self.collectible_targets(
                            plane,
                            record,
                            categories=pure_categories or categories,
                            allow_flight=self.collectible_flight_enabled(plane),
                            region_mode=region_mode,
                            regions=regions,
                        )
                    )
                    need_audit = (plane in reset_planes) or plane_needs_live_calibration(
                        record, panel_store, plane, open_target_count=open_cnt
                    )
                    if need_audit:
                        try:
                            pre_stats = audit_plane_explore_panel(self, plane)
                            if pre_stats:
                                reconcile_route_record(record, pre_stats)
                                record.save()
                                panel_store = ExplorePanelStore.for_config(self.config)
                            if not turn_stopped(self.config):
                                claim_explore_rewards(self, plane)
                        except SCHEDULER_ERRORS:
                            raise
                        except Exception as e:
                            logger.warning(f'WorldCollectibles: pre-route Explore panel sync skipped: {e}')
                        if not self.bigmap_plane_set(plane):
                            continue

                before_known = len(record.entries)
                before_harvest = sum(self.collected_counts.values())
                if core_categories:
                    self.collect_plane(
                        plane,
                        record,
                        categories=core_categories,
                        limit=limit,
                        region_mode=region_mode,
                        regions=regions,
                    )
                elif has_egg_category:
                    self.collect_plane(
                        plane,
                        record,
                        categories=('kibo_egg',),
                        limit=limit,
                        region_mode=region_mode,
                        regions=regions,
                    )
                if getattr(self, '_facility_short_items', None) and not limit.reached():
                    self.farm_missing_facility_materials(plane, record, limit=limit)
                    if not limit.reached() and self.bigmap_plane_set(plane):
                        self.collect_plane(
                            plane,
                            record,
                            categories=('facility',),
                            limit=limit,
                            region_mode=region_mode,
                            regions=regions,
                        )
                plane_progressed = (sum(self.collected_counts.values()) > before_harvest) or (
                    len(record.entries) != before_known
                )
                # Closed-loop official 探索度 reconciliation & safe regional reward claim on open-world planes
                # (runs even if limit.reached() just fired whenever progress was made on this plane, so
                # explore_panel.json, Dashboard cards, and false-positive checks never lag across 30m slices!)
                # Not after a stop: reading and claiming take 2 to 5 min a map, the next turn does it
                if auto_calibrate and plane in (100000, 101000) and not turn_stopped(self.config) and (
                        not limit.reached() or plane_progressed):
                    try:
                        stats = audit_plane_explore_panel(self, plane)
                        panel_store = ExplorePanelStore.for_config(self.config)
                        reopened = reconcile_route_record(
                            record,
                            stats,
                            reopen_done_min_age=4 * 3600.0,
                            reopen_failed_min_age=900.0,
                        )
                        reopened_cats = tuple(cat for cat in core_categories if reopened.get(cat, 0) > 0)
                        if reopened_cats and not limit.reached():
                            logger.info(
                                f'WorldCollectibles: closed-loop catch-up pass on {MapPlane.find(plane).cn} '
                                f'for {reopened_cats}'
                            )
                            if self.bigmap_plane_set(plane):
                                self.collect_plane(
                                    plane,
                                    record,
                                    categories=reopened_cats,
                                    limit=limit,
                                    region_mode=region_mode,
                                    regions=regions,
                                )
                    except SCHEDULER_ERRORS:
                        raise
                    except Exception as e:
                        logger.warning(f'WorldCollectibles: official Explore panel reconciliation skipped: {e}')
                    try:
                        if not turn_stopped(self.config):
                            claim_explore_rewards(self, plane)
                    except SCHEDULER_ERRORS:
                        raise
                    except Exception as e:
                        logger.warning(f'WorldCollectibles: regional explore reward claim skipped: {e}')
                logger.attr('ExploreProgress', self.explore_progress_summary(plane, record))

            # Progressive easy-to-hard 27-type open-world Exploration Challenge (`探索挑战`) & 3★ minigame sweep
            # (periodic wild `kibo_egg` nests do not count toward regional `探索度` and never block challenges)
            check_pure_cats = core_categories or pure_categories
            run_minigames = ('minigame' in categories) or (mg_mode == 'always')
            if not run_minigames and mg_mode == 'after_pure' and not limit.reached():
                pure_remaining = any(
                    self.collectible_targets(
                        MapPlane.find(p).id,
                        record,
                        categories=check_pure_cats,
                        allow_flight=self.collectible_flight_enabled(MapPlane.find(p).id),
                        region_mode=region_mode,
                        regions=regions,
                    )
                    for p in active_planes
                    if MapPlane.find(p).id in COLLECTIBLE_PLANES and check_pure_cats
                )
                run_minigames = not pure_remaining
            if run_minigames and not limit.reached():
                mg_planes = [MapPlane.find(p).id for p in active_planes if MapPlane.find(p).id in (100000, 101000)]
                if mg_planes:
                    from tasks.explore.minigames.runner import WorldMinigames
                    mg_runner = WorldMinigames(config=self.config, device=self.device)
                    # The child uses the same account and device. Keep the node
                    # checks made before the sweep and save changes in our finally.
                    mg_runner.teleports_activated = self.teleports_activated
                    mg_runner.teleport_locked = self.teleport_locked
                    mg_runner.nav_fly_has_stamina = self.nav_fly_has_stamina
                    mg_runner.sweep_easy_to_hard(
                        planes=mg_planes,
                        record=record,
                        limit=limit,
                        region_mode=region_mode,
                        regions=regions,
                    )
                    self.collected_counts['chest'] += mg_runner.chest_count
                    if getattr(mg_runner, '_mg_exit_unresolved', False) is True:
                        # A timed challenge still owns the screen. Do not start a new
                        # route or press BACK through an unknown result: a wait, not the
                        # end of a turn.
                        self.config.task_delay(minute=1)
                        return

            # Sweep periodic wild `kibo_egg` nests AFTER permanent 100% regional exploration targets & challenges
            if core_categories and has_egg_category and not limit.reached():
                for plane in active_planes:
                    if plane not in COLLECTIBLE_PLANES or limit.reached():
                        break
                    if self.bigmap_plane_set(plane):
                        self.collect_plane(
                            plane,
                            record,
                            categories=('kibo_egg',),
                            limit=limit,
                            region_mode=region_mode,
                            regions=regions,
                        )
        finally:
            record.save()
            self.world_teleports_save(teleports)
            update_live_scanning_region(self.config, record, panel_store=panel_store, idle=True)
            self.update_explore_dashboard(record)
        try:
            from tasks.explore.report import export_explore_report
            export_explore_report(config_name=self.config.config_name)
        except Exception as e:
            logger.warning(f'WorldCollectibles: failed to export explore report: {e}')
        logger.attr('CollectiblesHarvested', dict(self.collected_counts))
        self.ui_goto_main()
        harvested_any = sum(self.collected_counts.values()) > 0
        if auto_continue and (limit.reached() or harvested_any) and self.has_remaining_targets(
            record, active_planes, categories, region_mode=region_mode, regions=regions
        ):
            logger.info('WorldCollectibles: uncollected targets remain, go on in the next turn')
            turn_delay(self.config, more=True)
        else:
            turn_delay(self.config, more=False)


# Alias exposed for scheduler / task wiring
WorldExplore = WorldCollectibles
