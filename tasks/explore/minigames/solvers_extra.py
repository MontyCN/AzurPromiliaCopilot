"""
Remaining Open-World Exploration Challenge (`探索挑战`) 3-Star Solvers:
- `T14` (`辉印祭坛` & child `type=39` `列序石柱` / `T08` / `T09` / `T13` / guard camp / dark crystal)
- `T07` & `T16` (`祖赞卡之梯` / 图腾叠叠乐, `pageDieDieLe` predictive Lissajous drop-lead solver)
- `T18` (`花灵演奏`, `pageMusicGame` chart-driven single/dual/hold rhythm player)
- `T24` (mole game, sign and HUD observation)
- `T35` (`奇波好伙伴`, `pageKiboLinkGame` `<=2`-bend BFS 连连看 solver on `10×8` & `11×8` boards)
- `T41` (`数绵羊`, `PageCountCloud` rail-camera white `浮云` detector with distractor rejection)

Strictly follows ALAS/SRC state-machine principles: zero `time.sleep`, pure `self.loop()` + `Timer` +
`TouchBuilder.wait(...)`, zero `秘虹晶` spending, and 40 m `field_special_kibo()` zero-attack guard.
"""
from __future__ import annotations

import math
import time as _time
from collections import deque
from typing import Iterable, Optional

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from module.ocr.ocr import Ocr
from tasks.explore.minigames.data import MinigameObject, MinigameSpec, load_minigames
from tasks.explore.minigames.look_time import EXIT_AGAIN
from tasks.map.world.world import FAILED, SKIP

# Interior of the board frame, excluding the clock and the reset control. Card centres are measured.
T35_BOARD_ROI = (270, 78, 1010, 644)

# PageCountCloud (bid=336972): img_score top-right (1014..1180, 12..88), img_Slider bottom (352..928, 652..720)
T41_PLAYFIELD_ROI = (80, 115, 1200, 635)
OCR_T41_SCORE = Ocr((1114, 44, 1187, 88), name='OCR_T41_SCORE')

# Exact 26-step Hamiltonian path on Z_3^3 visiting all 27 (上层=0, 中层=1, 下层=2) states without repeats
_S9 = (2, 2, 1, 2, 2, 1, 2, 2)
T14_PILLAR_HAMILTONIAN: tuple[int, ...] = _S9 + (0,) + _S9 + (0,) + _S9


def _modular_gray(states: int, layers: int = 3) -> tuple[int, ...]:
    """Layers to press, one +1 turn each, visiting every combination of `states` positions per layer once."""
    def code(c):
        d = [(c // states ** i) % states for i in range(layers)] + [0]
        return [(d[i] - d[i + 1]) % states for i in range(layers)]

    presses = []
    for c in range(1, states ** layers):
        presses.append(next(i for i, (a, b) in enumerate(zip(code(c), code(c - 1))) if a != b))
    # Layer 0 of the code is the fastest digit; keep the ring order of the 3-state path (下层 turns most).
    return tuple(2 - i for i in presses)


# 12-16 19:10-19:15 PL10218: both 6040900 pillars ran the whole 27-state path and neither solved (the 6021530
# pillars of 10203/10210/10217/12065 all solved within it). Their blueprint (300088, ast_level_pet_puzzle_forestfield_
# organ) takes the turn angle per instance (Rvalue, server-synced), so a ring can have four positions. The 63 turns
# below visit all 4^3 press combinations, which also cover every 3- and 2-position combination.
T14_PILLAR_HAMILTONIAN_4: tuple[int, ...] = _modular_gray(4)


def parse_t14_child_ids(spec: MinigameSpec) -> list[int]:
    """Return ordered child `PlayableId01..03` IDs for a `T14 辉印祭坛` spec."""
    params = spec.parsed_params()
    out: list[int] = []
    for key in ('PlayableId01', 'PlayableId02', 'PlayableId03'):
        val = params.get(key, '')
        if val.isdigit():
            out.append(int(val))
    return out


def child_playable_spec(parent_spec: MinigameSpec, child_id: int) -> Optional[MinigameSpec]:
    """Load a `type=39` child playable from `minigames.json['child_playables']` as a `MinigameSpec`."""
    raw = load_minigames().get('child_playables', {}).get(str(int(child_id)))
    if not raw:
        return None
    objs = tuple(
        MinigameObject(
            idx=int(o[0]),
            spawner=int(o[1]),
            dx=float(o[2]),
            dz=float(o[3]),
            dy=float(o[4]),
            expand_id=int(o[5]) if len(o) > 5 else 0,
            tag=str(o[6] or '') if len(o) > 6 else '',
        )
        for o in raw.get('objects', ())
    )
    pos = raw['pos']
    return MinigameSpec(
        id=int(raw['id']),
        wm_id=0,
        type=int(raw.get('type', 39) or 39),
        plane=parent_spec.plane,
        region=parent_spec.region,
        pos=(float(pos[0]), float(pos[1]), float(pos[2])),
        scores=(),
        reward='',
        appear='',
        forbid_fly=False,
        forbid_mount=False,
        can_restart=True,
        range=30.0,
        objects=objs,
        str_param=str(raw.get('str_param', '') or ''),
        flt_param=str(raw.get('flt_param', '') or ''),
        int_param=str(raw.get('int_param', '') or ''),
    )


def detect_t16_carrier_x(prev_img: np.ndarray, cur_img: np.ndarray) -> Optional[float]:
    """
    Detect the horizontal pixel X of the oscillating overhead Zuzanka carrier/totem between two
    consecutive 1280x720 frames inside `(x=360..920, y=85..295)`.
    """
    if prev_img is None or cur_img is None or prev_img.shape != cur_img.shape:
        return None
    if cur_img.shape[0] < 310 or cur_img.shape[1] < 930:
        return None
    x1, y1, x2, y2 = 360, 85, 920, 295
    diff = np.abs(cur_img[y1:y2, x1:x2].astype(np.int16) - prev_img[y1:y2, x1:x2].astype(np.int16)).max(axis=2)
    mask = (diff >= 24).astype(np.uint8)
    if int(mask.sum()) < 90:
        return None
    xs = np.where(mask > 0)[1]
    return float(x1 + np.median(xs))


def should_drop_t16_block(
    samples: list[tuple[float, float]],
    x_tower: float = 640.0,
    lead_s: float = 0.22,
    tol_px: float = 20.0,
) -> bool:
    """
    Predict whether pressing `btn_Place` right now will drop the Zuzanka totem within `±tol_px` of
    `x_tower`, accounting for horizontal inertia over `t_fall = 0.169s` + input latency (`lead_s`).
    """
    if len(samples) < 2:
        return False
    (t0, x0), (t1, x1) = samples[-2], samples[-1]
    dt = t1 - t0
    if dt <= 0.02 or dt > 0.9:
        return False
    vx = (x1 - x0) / dt
    if abs(vx) < 25.0 or abs(vx) > 900.0:
        return False
    pred_x = x1 + vx * lead_s
    approaching = (x1 - x_tower) * vx < 0 or abs(x1 - x_tower) <= tol_px * 0.7
    return approaching and abs(pred_x - x_tower) <= tol_px


def resolve_music_chart(music_db: dict, track_name: str, music_name: str = '') -> list[tuple[float, int, float]]:
    """
    Resolve a `T18 花灵演奏` `noteTrackName` to its sorted `[(hit_s, note_type, duration_s), ...]` list.
    Handles `Jenga_BPM102` (empty stub asset) -> `jenga` (`beatgame_06`, 66 notes @ BPM 102) per
    `music_game_config.asset` (`bid=198590`).
    """
    # PL20357 shows blue/blue/blue/pink/pink, with 783/1304/783/1304 ms gaps.
    # The active BeatGame_01 audio event selects the 40-note chart. The raw P3
    # track asset has 75 notes including an extra blue 188 ms after the first.
    if music_name == 'Play_Music_GamePlay_BeatGame_01' and track_name == 'P3_BeatGame_T_115':
        track_name = 'beatgame_01'
    candidates = [track_name]
    if track_name == 'Jenga_BPM102':
        candidates.extend(['jenga', 'beatgame_06'])
    elif track_name:
        candidates.append(track_name.lower())
    for key in candidates:
        entry = music_db.get(key)
        notes = entry.get('notes') if isinstance(entry, dict) else None
        if notes:
            try:
                chart = sorted((float(t), int(kind), float(hold)) for t, kind, hold in notes)
            except (TypeError, ValueError, OverflowError):
                return []
            if all(kind in (1, 2, 3) and math.isfinite(t) and t >= 0 and math.isfinite(hold) and hold >= 0
                   for t, kind, hold in chart):
                return chart
    return []


def group_music_chords(
    notes: Iterable[tuple[float, int, float]],
    chord_tol: float = 0.040,
) -> list[tuple[float, bool, bool, float]]:
    """
    Group raw `(hit_s, note_type, duration_s)` notes into frame-accurate execution events
    `(hit_s, hit_left, hit_right, hold_s)`:
    - `note_type == 1`: Left (Blue)
    - `note_type == 2`: Right (Pink)
    - `note_type == 3` or simultaneous `1 + 2` within `chord_tol`: Dual (Left + Right)
    """
    sorted_notes = sorted(notes, key=lambda x: x[0])
    events: list[tuple[float, bool, bool, float]] = []
    for hit_s, ntype, dur_s in sorted_notes:
        left = ntype in (1, 3)
        right = ntype in (2, 3)
        if events and abs(hit_s - events[-1][0]) <= chord_tol:
            pt, pl, pr, pd = events[-1]
            events[-1] = (pt, pl or left, pr or right, max(pd, float(dur_s)))
        else:
            events.append((float(hit_s), left, right, max(0.0, float(dur_s))))
    return events




def solve_lianliankan_pair(grid: list[list[int]]) -> Optional[tuple[tuple[int, int], tuple[int, int]]]:
    """
    Find one valid `<= 2`-bend (`<= 3` orthogonal segments) matching tile pair `((r1, c1), (r2, c2))`
    on an `H × W` integer board (`0` = empty/disabled, `> 0` = species label), allowing outer-border
    routing on `(H + 2) × (W + 2)`.
    """
    h = len(grid)
    w = len(grid[0]) if h else 0
    if h == 0 or w == 0:
        return None
    pad = [[0] * (w + 2) for _ in range(h + 2)]
    by_val: dict[int, list[tuple[int, int]]] = {}
    for r in range(h):
        for c in range(w):
            v = int(grid[r][c])
            pad[r + 1][c + 1] = v
            if v > 0:
                by_val.setdefault(v, []).append((r, c))

    dirs = ((-1, 0), (1, 0), (0, -1), (0, 1))
    for _val, cells in by_val.items():
        if len(cells) < 2:
            continue
        targets = {(r + 1, c + 1): (r, c) for r, c in cells}
        for sr, sc in cells:
            pr, pc = sr + 1, sc + 1
            best_turns = [[[4] * 4 for _ in range(w + 2)] for _ in range(h + 2)]
            q: deque[tuple[int, int, int, int]] = deque()
            for d_idx, (dr, dc) in enumerate(dirs):
                nr, nc = pr + dr, pc + dc
                if 0 <= nr < h + 2 and 0 <= nc < w + 2:
                    best_turns[nr][nc][d_idx] = 0
                    q.append((nr, nc, d_idx, 0))
            while q:
                r, c, d_idx, turns = q.popleft()
                if turns > best_turns[r][c][d_idx]:
                    continue
                if (r, c) in targets and (r, c) != (pr, pc):
                    return (sr, sc), targets[(r, c)]
                if pad[r][c] != 0:
                    continue
                for nd_idx, (dr, dc) in enumerate(dirs):
                    nt = turns + (0 if nd_idx == d_idx else 1)
                    if nt > 2:
                        continue
                    nr, nc = r + dr, c + dc
                    if 0 <= nr < h + 2 and 0 <= nc < w + 2 and nt < best_turns[nr][nc][nd_idx]:
                        best_turns[nr][nc][nd_idx] = nt
                        if nd_idx == d_idx:
                            q.appendleft((nr, nc, nd_idx, nt))
                        else:
                            q.append((nr, nc, nd_idx, nt))
    return None


def solve_lianliankan_board(grid: list[list[int]]) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """Iteratively solve a `T35` 连连看 board, returning the ordered list of `((r1, c1), (r2, c2))` taps."""
    work = [list(row) for row in grid]
    moves: list[tuple[tuple[int, int], tuple[int, int]]] = []
    while True:
        pair = solve_lianliankan_pair(work)
        if pair is None:
            break
        (r1, c1), (r2, c2) = pair
        work[r1][c1] = 0
        work[r2][c2] = 0
        moves.append(pair)
    return moves


def parse_t35_disabled_cells(raw: str) -> set[tuple[int, int]]:
    """Parse `disabledCells#0,0;1,1;...` into `{(row, col), ...}`."""
    out: set[tuple[int, int]] = set()
    for tok in str(raw or '').split(';'):
        parts = tok.strip().split(',')
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            out.add((int(parts[0]), int(parts[1])))
    return out


def cluster_t35_board_icons(
    image: np.ndarray,
    width: int,
    height: int,
    disabled: set[tuple[int, int]],
    roi: tuple[int, int, int, int] = T35_BOARD_ROI,
    n_species: int = 8,
) -> tuple[list[list[int]], dict[tuple[int, int], tuple[int, int]]]:
    """Only return a grid for a verified complete deal. Never invent pairs for odd or unknown images."""
    from tasks.explore.minigames.kibo_link import read_board

    board = read_board(image, width, height, disabled, roi)
    if board is None or max(max(row) for row in board.grid) != n_species:
        return [[0] * width for _ in range(height)], {}
    return board.grid, board.centers


def detect_t41_white_sheep_blobs(image: np.ndarray) -> list[tuple[int, int, int]]:
    """
    Detect pure-white/cream `浮云` wool targets in `PageCountCloud` (`T41 数绵羊`) inside
    `T41_PLAYFIELD_ROI = (80, 115, 1200, 635)` while rejecting brown/grey distractors (`重岩蹄` / `咩嗷仔`).
    """
    if image is None or getattr(image, 'ndim', 0) < 3 or image.shape[0] < 650:
        return []
    x1, y1, x2, y2 = T41_PLAYFIELD_ROI
    roi = image[y1:y2, x1:x2]
    hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)
    mask = ((hsv[:, :, 1] <= 46) & (hsv[:, :, 2] >= 202)).astype(np.uint8)
    kernel = np.ones((3, 3), dtype=np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    num, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    out: list[tuple[int, int, int]] = []
    for idx in range(1, num):
        area = int(stats[idx, cv2.CC_STAT_AREA])
        if area < 180 or area > 8500:
            continue
        bw = int(stats[idx, cv2.CC_STAT_WIDTH])
        bh = int(stats[idx, cv2.CC_STAT_HEIGHT])
        aspect = bw / max(float(bh), 1.0)
        if aspect < 0.40 or aspect > 2.6:
            continue
        cx = int(round(x1 + centroids[idx][0]))
        cy = int(round(y1 + centroids[idx][1]))
        out.append((cx, cy, area))
    out.sort(key=lambda item: item[2], reverse=True)
    return out


class ExtraMinigameSolversMixin:
    """Solvers for `T07`, `T14`, `T16`, `T18`, `T24`, `T35`, and `T41`."""

    def solve_t14_altar(self, spec: MinigameSpec) -> str:
        """T14 辉印祭坛. Only the parent has rewards, after all three pillars are repaired."""
        from tasks.explore.minigames.altar import altar

        return altar(self, spec)

    def _t16_start(self, spec, base):
        """
        Press the build row of the pedestal (prompt.open_prompt).

        12-21 20:29 20100 read 堆叠抱枕 twice and left because the hero stood 0.2 m off a recorded pose; 20:27 10222
        stood 1.2 m beside its stump with no row and left. An existing tower offers its teardown, which is not ours
        to press here.
        """
        from tasks.explore.minigames.prompt import open_prompt

        if not self._mg_move_to(spec.plane, base, threshold=2.2, allow_fly=False, timeout=12.):
            return False
        return open_prompt(self, spec, base, ('堆叠抱枕', '搭建祖赞卡之梯'),
                           refuse=('拆除', '推倒抱枕', '重置', '重新搭建', '宝箱'))

    def solve_t16_zuzanka_stack(self, spec: MinigameSpec) -> str:
        """Start only from the build row. An existing tower offers a single-tap teardown."""
        from assets.explore.asset import MG_DRAWER_START
        from module.base.lang import game_lang
        from tasks.explore.minigames.totem import inspect_totem, play_totem
        from tasks.map.world.world import DONE

        bases = spec.objects_by_tag('base') or spec.objects_by_spawner(6044001, 6040970, 6044000)
        if len(bases) != 1:
            return SKIP
        self._mg_dismount()
        if not self._t16_start(spec, spec.object_world_pos(bases[0])):
            from tasks.explore.minigames.totem import standing_tower
            from tasks.explore.minigames.totem_demolish import chests_checked, demolish, may_demolish

            # 10221 09:09, 10223 12:31, 10224 12:32 (d14): the earlier round's tower still stood with only
            # 拆除 and 宝箱 offered. Phase 1: open the chests it left (walking to their known places when no
            # row is in reach, once per tower), never 拆除. Phase 2: a gated demolish, then a full round.
            tower, chest = standing_tower(self)
            from tasks.explore.minigames.totem_demolish import round_claimed

            if chest or (tower and not chests_checked(self, spec) and not round_claimed(self, spec)):
                from tasks.explore.minigames.rewards import collect_result
                from tasks.explore.minigames.totem_demolish import mark_chests_checked

                logger.info(f'T16 pl={spec.id}: a standing tower left its chests, opening them')
                collect_result(self, spec, gold=False)
                mark_chests_checked(self, spec)
                return FAILED
            if not (tower and may_demolish(self, spec) and demolish(self, spec)
                    and self._t16_start(spec, spec.object_world_pos(bases[0]))):
                return FAILED
        pillow = spec.id == 20100 and game_lang() == 'cn'
        if pillow:
            from tasks.explore.minigames.totem_pillow import inspect_pillow

            tiers = inspect_pillow(self, spec)
        else:
            tiers = inspect_totem(self)
        if tiers is None:
            if pillow and not self.is_in_main():
                self._mg_exit_unresolved = True
            return FAILED
        if tiers == (0, 1, 2):
            # The green ticks persist when the physical tower has been taken down.
            # Do not start a new round to check a previously completed challenge.
            logger.info(f'T16 pl={spec.id}: all three rewards checked on the challenge panel')
            self.device.key_back()
            for _ in self.loop(skip_first=False, timeout=5.):
                if self.appear(POPUP_CONFIRM):
                    return FAILED
                if self.is_in_main():
                    self._mg_checked_totem = spec.id
                    return DONE
            return FAILED
        if pillow and tiers:
            # Only the empty, first-run pillow preview has been verified.
            # A partial tower can offer a paid reset or demolition.
            self.device.key_back()
            return FAILED
        if not self.appear_then_click(MG_DRAWER_START):
            return FAILED
        if not pillow:
            return play_totem(self, spec)
        self._mg_exit_unresolved = True
        result = play_totem(self, spec)
        if self.is_in_main() and not self.appear(POPUP_CONFIRM) and not self._mg_is_challenge_hud():
            self._mg_exit_unresolved = False
        return result

    def _t18_sync(self, charts):
        from assets.base.popup.asset import GUIDE_CARD_CHECK
        from tasks.explore.minigames.flower_music import (
            HIT_X, SCROLL_SPEED, STILL_IN_WORLD, controls_visible, identify_chart, opening_heads,
        )

        controls_at = None
        observations = []
        intervals = []
        start = entry = _time.monotonic()
        world_frames = 0
        transition_seen = False
        for _ in self.loop(skip_first=False, timeout=24.0):
            end = _time.monotonic()
            frame_time = end - start
            # A long interruption is not the age of the next screenshot. When
            # frames are sparse, use half of a normal 360 ms capture instead.
            captured = end - (frame_time / 2 if frame_time < 1.6 else 0.18)
            start = end
            if self.appear(GUIDE_CARD_CHECK):
                transition_seen = True
                self.handle_guide_card()
                controls_at = None
                observations.clear()
                intervals.clear()
                continue
            if self.is_in_main():
                # PL12038: the interact row vanished between OCR and the tap.
                # Retry only on an uninterrupted world HUD, never after a guide,
                # cutscene, unclear opening, or dialog.
                if self.appear(POPUP_CONFIRM):
                    return None
                world_frames += 1
                if not transition_seen and world_frames >= 4 and end - entry >= 4.:
                    return STILL_IN_WORLD
                continue
            transition_seen = True
            if not controls_visible(self):
                continue
            if controls_at is None:
                controls_at = captured
                continue
            if frame_time <= 1.4:
                intervals.append(frame_time)
            if captured - controls_at < 2.8:
                continue
            if self.appear(POPUP_CONFIRM):
                return None
            for kind, x in opening_heads(self.device.image):
                observations.append((captured + (x - HIT_X) / SCROLL_SPEED, kind))
            match = identify_chart(charts, controls_at, observations)
            if match:
                track, origin = match
                interval = float(np.median(intervals[-5:])) if intervals else .36
                logger.info(f'T18: matched {track} on {len(observations)} note observations, '
                            f'frame interval {interval:.3f}s')
                return track, origin, interval
        return None

    def _t18_result(self, spec):
        from assets.explore.asset import MG_MUSIC_RESULT_CHECK, MG_MUSIC_RESULT_END
        from tasks.explore.minigames.flower_music import OCR_MUSIC_COMPLETION, completion_percent
        from tasks.explore.minigames.rewards import collect_result

        previous = None
        completion = None
        again = Timer(EXIT_AGAIN)
        for _ in self.loop(skip_first=False, timeout=18.0):
            if self.is_in_main():
                # Claim unlocked lower tiers, but do not let an iron chest picked
                # from near the gold slot override the actual result (PL20357 B).
                required = spec.target_3star_score
                gold = completion is not None and required is not None and completion >= required / 100
                return collect_result(self, spec, gold=gold, verified=completion is not None and completion > 0)
            if self.appear(POPUP_CONFIRM):
                return FAILED
            if self.appear_then_click(GET_REWARD):
                continue
            if completion is not None:
                if again.reached() and self.appear(MG_MUSIC_RESULT_END):
                    self.device.click(MG_MUSIC_RESULT_END)
                    again.reset()
                continue
            # PL20213 at dusk: translucent score labels match at 0.835–0.842
            # even on a settled frame. Keep the opaque exit button at full confidence.
            if self.appear(MG_MUSIC_RESULT_END) and self.appear(MG_MUSIC_RESULT_CHECK, similarity=.80):
                value = completion_percent(OCR_MUSIC_COMPLETION.ocr_single_line(self.device.image))
                if value is not None and value == previous:
                    # PL20357: the result is a percentage, not a count of the
                    # highest-tier chests. The reward collector verifies gold.
                    logger.info(f'T18 pl={spec.id}: completion {value:.2f}%')
                    self.device.click(MG_MUSIC_RESULT_END)
                    completion = value
                    again.reset()
                previous = value
            else:
                previous = None
        return FAILED

    def _t18_touch_petal(self, spec, base):
        from tasks.explore.minigames.flower_music import step_off_flower

        # PL62067 had the row at 1.86 m. Walking onto the base lost it.
        keywords = ('触摸花瓣',)
        prompt = self._mg_trigger_prompt(spec, keywords=keywords, wait_s=1.5)
        if prompt is not None:
            return prompt == '触摸花瓣'
        if not self.is_in_main() or self.is_field_combat():
            return False
        goal, threshold = base, 1.2
        minimap = getattr(self, 'minimap', None)
        if minimap is not None:
            fix = minimap.update(self.device.image, rotation=False)
            if fix.position is None or fix.similarity < .68 or fix.inlier < .42:
                return False
            distance = math.dist(fix.position, base[:2])
            if distance < .60:
                # PL20212: no prompt on the bud (0.42 m), visible at 1.14 m.
                goal = step_off_flower(self, spec, base, fix.position)
                if goal is None:
                    return False
                threshold = .45
                logger.info(f'T18 pl={spec.id}: stepping off flower at {distance:.2f}m')
        arrived = self._mg_move_to(spec.plane, goal, threshold=threshold, speed='walk',
                                   allow_fly=False, timeout=12.)
        if not self.is_in_main() or self.is_field_combat():
            return False
        prompt = self._mg_trigger_prompt(spec, keywords=keywords, wait_s=1.)
        if prompt is None and arrived and self.is_in_main() and not self.is_field_combat():
            self._mg_face_nearby(base)
            prompt = self._mg_trigger_prompt(spec, keywords=keywords, wait_s=2.8)
        return prompt == '触摸花瓣'

    def solve_t18_flower_music(self, spec: MinigameSpec) -> str:
        """Touch the petal, wait through the cutscene/guide and synchronise with the moving staff."""
        from tasks.explore.minigames.flower_music import (
            STILL_IN_WORLD, OpeningCalibration, SongClock, controls_visible, input_lead, opening_heads, play_due,
        )

        # PL20213 and PL20357 both specify the same P3 track and audio event.
        # The former actually plays beatgame_08, the latter beatgame_01.
        db = load_minigames().get('music', {})
        charts = {k: resolve_music_chart(db, k) for k in db if k.startswith('beatgame_')}
        starts = spec.objects_by_tag('base') or spec.objects_by_spawner(6021180)
        if not any(charts.values()) or len(starts) != 1:
            return SKIP
        self._mg_dismount()
        base = spec.object_world_pos(starts[0])
        if not self._t18_touch_petal(spec, base):
            return FAILED

        self.device.screenshot_interval_set(0.1)
        try:
            match = self._t18_sync(charts)
            if match is STILL_IN_WORLD:
                logger.info(f'T18 pl={spec.id}: still in the world, rechecking petal once')
                if self.is_field_combat() or not self._t18_touch_petal(spec, base):
                    return FAILED
                match = self._t18_sync(charts)
                if match is STILL_IN_WORLD:
                    return FAILED
            if match is None:
                logger.warning(f'T18 pl={spec.id}: missing or ambiguous song opening')
                return FAILED
            track, origin, frame_time = match
            notes = charts[track]
            chords = group_music_chords(notes)
            clock = SongClock(origin, frame_time)
            lead = input_lead(frame_time)
            calibration = OpeningCalibration(lead)
            logger.info(f'T18 pl={spec.id}: {len(chords)} notes, synced at {_time.monotonic() - origin:.3f}s '
                        f'with {lead:.3f}s input lead')
            index = 0
            start = _time.monotonic()
            lost = Timer(1.4, count=3)
            timing = {'skipped': 0}
            animated = 0
            initial_origin = origin
            for _ in self.loop(timeout=chords[-1][0] + chords[-1][3] + 1):
                now = _time.monotonic()
                if self.is_in_main() or self.appear(POPUP_CONFIRM):
                    return FAILED
                if not controls_visible(self):
                    # A pressed key can briefly be animated. Do not send further input
                    # until both controls have been independently reacquired.
                    animated += 1
                    if lost.start().reached():
                        logger.warning(f'T18 pl={spec.id}: lost controls at note {index}/{len(chords)}')
                        return FAILED
                    start = now
                    continue
                lost.clear()
                if 0.05 <= now - start <= 1.4:
                    frame_time = 0.7 * frame_time + 0.3 * (now - start)
                    origin = clock.update(now, opening_heads(self.device.image), notes)
                sent = index - timing['skipped']
                adjusted = calibration.update(self.device.image, sent)
                if adjusted != lead:
                    logger.info(f'T18 pl={spec.id}: empty score bar after {sent} played notes, '
                                f'input lead {lead:.3f}s -> {adjusted:.3f}s')
                    lead = adjusted
                index = play_due(self.device, chords, index, _time.monotonic() - origin + lead, frame_time,
                                 timing=timing)
                if index == len(chords):
                    break
                start = _time.monotonic()
            else:
                return FAILED
            logger.info(f'T18 pl={spec.id}: skipped {timing["skipped"]}/{len(chords)} late notes, '
                        f'{animated} frames without controls, phase shift {origin - initial_origin:+.3f}s, '
                        f'dispatch cost {timing.get("overhead_ms", 0.):.1f}ms')
        finally:
            self.device.screenshot_interval_set()

        return self._t18_result(spec)

    def solve_t24_pot_whack_wumi(self, spec: MinigameSpec) -> str:
        """阻止捣乱的地息灵. Track raised targets and verify score changes during the timed challenge."""
        from tasks.explore.minigames.mole import observe_mole

        return observe_mole(self, spec)

    def solve_t35_kibo_link(self, spec: MinigameSpec) -> str:
        """奇波好伙伴. Validate the board before touching cards and recheck after each pair."""
        from tasks.explore.minigames.kibo_link import play_board, start_link_retry
        from tasks.explore.minigames.runner import find_safe_interact_row

        starts = spec.objects_by_spawner(30054)
        if len(starts) != 1:
            return FAILED
        start = spec.object_world_pos(starts[0])
        self._mg_dismount()
        if not self._mg_move_to(spec.plane, start, threshold=1.8, allow_fly=False, timeout=15.):
            return FAILED
        actions = ('奇波好伙伴', '连连看', '挑战开始', '开始挑战', '调查')
        previous = None
        for _ in self.loop(skip_first=False, timeout=5.):
            if not self.is_in_main() or self.appear(POPUP_CONFIRM):
                return FAILED
            row = find_safe_interact_row(self.device.image, keywords=actions)
            if row and row[0] in actions and row[0] == previous:
                self.device.click(row[1])
                break
            previous = row[0] if row else None
        else:
            return FAILED
        self._mg_settle(1.0)
        self._mg_dismiss_intro()
        if start_link_retry(self):
            logger.info(f'T35 pl={spec.id}: silver and bronze already checked, retrying for gold')
            self._mg_settle(2.4)
        # A card is touched once: after a faster look the board may not take the touch yet
        self.device.screenshot_interval_set(.3)
        try:
            return play_board(self, spec, T35_BOARD_ROI)
        finally:
            self.device.screenshot_interval_set()

    def solve_t41_count_cloud(self, spec: MinigameSpec) -> str:
        """数浮云. A numeric score and a white shape alone cannot identify a floating cloud."""
        from tasks.explore.minigames.count_cloud import play_cloud_challenge, start_cloud_challenge

        if not start_cloud_challenge(self, spec):
            return FAILED
        return play_cloud_challenge(self, spec)
