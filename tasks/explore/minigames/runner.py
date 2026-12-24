"""
Modular open-world Exploration Challenge (`探索挑战`) & 3-star Minigame solver engine.

Built cleanly on top of `WorldCollectibles` (3D aerial routing, `FieldCombat` with 40 m shiny
zero-attack guard, `ChestOpen`, and screenshot-driven state machines with zero `time.sleep`).
"""
import functools
import math
import re
import time
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from typing import Callable, Iterable, Optional

from alasio.base.exception import GameStuckError, GameTooManyClickError
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.page.asset import MENU_BACK, MENU_CLOSE
from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import (
    MG_CHALLENGE_CHECK,
    MG_DRAWER_GOLD,
    MG_DRAWER_SILVER,
    MG_DRAWER_START,
    MG_EXIT,
    MG_MUSIC_BLUE,
    MG_MUSIC_END,
    MG_MUSIC_PINK,
    MG_MUSIC_RESUME,
    MG_PHOTO_FOUND,
    MG_PHOTO_LOCK,
    MG_SUBMAP_CHALLENGE_CHECK,
    MG_SUBMAP_RESTART,
)
from module.base.button import ClickButton
from module.base.frames import debug_frames, save_frame
from module.base.lang import game_lang
from module.base.words import has_word, is_row, variants, word_pattern
from module.ocr.ocr import Ocr
from tasks.base.popup import (
    MINIGAME_START_BUTTON,
    OCR_MINIGAME_REWARD,  # noqa: F401 (the tests patch it here)
    OCR_MINIGAME_START,
    is_minigame_reward_header,
    read_minigame_reward_header,
)
from tasks.chest.chest import CHEST_INTERACTIONS
from tasks.combat.field import FIELD_REFUSED
from tasks.explore.collectibles import (
    OCR_SCENIC_VIEW,
    SCENIC_INTERACTIONS,
    SCENIC_SHUTTER,
    WorldCollectibles,
    is_scenic_camera_shutter,
)
from tasks.explore.minigames.data import (
    MinigameSpec,
    minigame_spec,
    minigame_specs,
    minigame_targets,
    solve_t08_tile_walk,
    solve_t09_pillar_toggles,
    solve_t13_monument_square,
)
from tasks.explore.minigames.solvers_extra import ExtraMinigameSolversMixin
from tasks.explore.minigames.stats import MinigameStats
from tasks.explore.solver_versions import FIGHT_TYPES
from tasks.map.control.waypoint import Waypoint
from tasks.map.keywords import MapPlane
from tasks.map.route.planner import RoutePlan, plan_route
from tasks.map.route.record import RouteRecord
from tasks.map.world.world import DONE, FAILED, SKIP

# Live-calibrated 1280x720 right-side world interact row (excludes right-edge Lv badges & skill cluster at x>=1000)
OCR_MG_INTERACT = Ocr((730, 190, 995, 545), name='OCR_MG_INTERACT')
OCR_MG_TOP_LEFT_GOAL = Ocr((18, 116, 280, 182), name='OCR_MG_TOP_LEFT_GOAL')
OCR_MG_SCORE = Ocr((1140, 82, 1265, 136), name='OCR_MG_SCORE')
# Compact confirm/join dialog window (replaces abused full-screen OCR_MG_FULL)
OCR_MG_DIALOG = Ocr((290, 220, 990, 520), name='OCR_MG_DIALOG')

# Live-calibrated common minigame HUD buttons (verified on 1280x720 T19)
MG_CONFIRM_BLANK = ClickButton((580, 610, 700, 660), name='MG_CONFIRM_BLANK')
SCENIC_VIEW_NEXT = ClickButton((734, 620, 774, 656), name='SCENIC_VIEW_NEXT')
_PROGRESS_PAIR_RE = re.compile(r'(\d+)\s*[/／]\s*(\d+)')
_VIEW_IDX_RE = re.compile(word_pattern('视角') + r'0?([1-9])')


def t21_valid_camera_indices(spec: MinigameSpec) -> list[int]:
    """
    Return 1-based `playableObjectIndex` camera slots (`tag == '1'`) for Type 21 (`pagePhotographPlayable`),
    prioritizing valid `18064` virtual cameras sorted by 3D distance to the hidden `tag == '2'` target.
    """
    cams = [o for o in spec.objects if o.tag == '1' or o.spawner in (18060, 18064)]
    if not cams:
        return [1]
    targets = [o for o in spec.objects if o.tag == '2']
    t_obj = targets[0] if targets else None
    valid_pairs: list[tuple[float, int]] = []
    for idx1, cam in enumerate(cams, start=1):
        if cam.spawner == 18064:
            dist = (
                math.sqrt((cam.dx - t_obj.dx) ** 2 + (cam.dz - t_obj.dz) ** 2 + (cam.dy - t_obj.dy) ** 2)
                if t_obj is not None
                else float(idx1)
            )
            valid_pairs.append((dist, idx1))
    if valid_pairs:
        valid_pairs.sort(key=lambda item: (item[0], item[1]))
        return [idx1 for _d, idx1 in valid_pairs]
    return list(range(1, len(cams) + 1))


def parse_progress_pair(text: str) -> Optional[tuple[int, int]]:
    """Extract `(current, total)` from top-left minigame HUD text such as `'击倒木桶 6/10'`."""
    m = _PROGRESS_PAIR_RE.search(str(text or ''))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))

FORBIDDEN_DIALOG_WORDS = (
    '秘虹晶', '购买', '抽取', '放生', '解散', '删除', '拆除', '拆解', '移出编队', '星结卡', '体力',
    # A stuck overlay-close retry must never confirm its way into logging the account out: these dialogs
    # reuse the same generic '确认'/'退出' button text as a harmless "exit this challenge" prompt, so they
    # can only be told apart by their title/body (2026-12-10: a stuck T11 cleanup confirmed exactly this
    # dialog and the game logged out to the login screen).
    '退出游戏', '退出登录', '返回登录', '登录界面', '退出账号', '切换账号', '注销',
    # JP: the same guards in the words of the JP client (購入 / 課金 / チャージ / お別れ (release) / 解散 / 削除 /
    # ゲーム終了 / ログアウト / ログイン画面 / アカウント / ステラカード / スタミナ)
    '購入', '課金', 'チャージ', 'お別れ', '解散', '削除', '撤去', '分解', '編成から外す', 'ステラカード', 'スタミナ',
    'ゲーム終了', 'ゲームを終了', 'ログアウト', 'ログイン画面', 'アカウント', 'タイトルに戻',
)
SAFE_TRIGGER_WORDS = (
    '奇波变身', '触摸花瓣', '触摸', '演奏', '歌唱', '挑战', '指路草', '风铃草',
    '神圣宝箱', '寻觅潜影', '景观点', '拍照点', '拍摄', '点燃', '熄灭', '火坛', '点火', '点亮',
    '神秘的蛋', '神秘', '牢笼', '机关', '解救', '打破',
    '阅读', '调查', '查看', '互动', '开启', '打开', '对话', '触碰', '开始', '游玩',
)
# The interaction rows of the JP client. Only the words the game's own data shows are here (the puzzle_interact
# words 調べる / 開く / 読む / 挑戦開始 / 聖なる宝箱 / 潜影探し (寻觅潜影), and 救出, インタラクト, 撮影): a row that
# holds none of them is left alone, which is the safe side
SAFE_TRIGGER_WORDS_JP = (
    '調べる', '開く', '読む', 'インタラクト', '挑戦', '開始', '救出', '撮影', '聖なる宝箱', '木製の宝箱',
    '宝箱を開ける', '潜影探し',
)
EXIT_CONFIRM_WORDS = ('退出', '放弃', '确认', '确定', '確認', 'やめる', '諦める', '挑戦を終了', '退出する')
# 是否要放弃当前挑战 / 是否退出当前挑战？, JP 現在の挑戦を諦めますか？ / 現在のチャレンジを終了しますか？
_CHALLENGE_EXIT_RE = re.compile(r'(?:放弃|退出|结束)(?:本次|当前|此次)?(?:挑战|小游戏|玩法)'
                                r'|(?:挑[戦戰]|チャレンジ)を?(?:放棄|諦め|終了)')


def _is_t31_row(text) -> bool:
    """The crate game's row: 深藏器中·乌咪 / 器に隠れる・ウミィ, the dot of either width."""
    text = str(text or '').replace('·', '').replace('・', '')
    return any(text == a + b for a in variants('深藏器中') for b in variants('乌咪'))


def _mg_arrived(result) -> bool:
    """goto returns the completed legs followed by the reason it stopped, including on failure."""
    return result is True or (isinstance(result, list) and result[-1:] == ['arrive'])


def find_safe_interact_row(image, keywords: Iterable[str] = SAFE_TRIGGER_WORDS) -> Optional[tuple[str, ClickButton]]:
    """
    OCR the right-side world interact prompt column `(730, 210, 995, 510)` and return
    `(text, ClickButton)` for the first safe row matching `keywords`.
    """
    kws = tuple(keywords)
    if game_lang() == 'jp' and kws == SAFE_TRIGGER_WORDS:
        kws = kws + SAFE_TRIGGER_WORDS_JP
    for res in OCR_MG_INTERACT.detect_and_ocr(image):
        txt = str(res.ocr_text or '').replace(' ', '').strip()
        if not txt or len(txt) > 16:
            continue
        if any(bad in txt for bad in FORBIDDEN_DIALOG_WORDS):
            continue
        for kw in kws:
            if kw in txt:
                return txt, res.button
            # A JP row that is the word, the whole of it or the part the screen leaves, is given as the CN word:
            # the solvers compare rows with CN words (== / in). A row that only holds the word stays as read
            if is_row(txt, kw):
                return kw, res.button
            if has_word(txt, kw):
                return txt, res.button
    return None


# Ordered easy-to-hard tiers across all 27 open-world Exploration Challenge (`探索挑战`) types (330 total)
MINIGAME_EASY_TO_HARD_TIERS: tuple[tuple[int, ...], ...] = (
    # Tier 1: Data-guided 1-shot challenges (wind chest, wind chime, pointing grass, sacred chest, photo, bird)
    (1, 6, 11, 17, 21, 31, 38),
    # Tier 2: Deterministic geometry puzzles & guarded camps/cages
    (3, 4, 8, 9, 12, 13, 23, 29),
    # Tier 3: 3D courses, Kibo transformations & world action challenges
    (2, 5, 19, 24, 26, 28),
    # Tier 4: Multi-organ altars & dedicated UI 3-star minigames
    (7, 14, 16, 18, 35, 41),
)


# Challenge kinds that are won by a fight: the purification camps (3), the guarded chests (12), the scarecrow
# defence (23), the guards of the rescue (28) and the strongholds (29). A board (13) only where an enemy group stands
# by it (MonumentSquare.guard_groups)
MINIGAME_FIGHT_TYPES = FIGHT_TYPES


def minigame_has_fight(spec: Optional[MinigameSpec]) -> bool:
    if spec is not None and spec.type == 14:
        # A T14 altar with a 击败守卫怪物 child (two 99010 guard groups) fights; the combat squad goes in first.
        from tasks.explore.minigames.solvers_extra import child_playable_spec, parse_t14_child_ids

        children = (child_playable_spec(spec, cid) for cid in parse_t14_child_ids(spec))
        return any(c is not None and c.objects_by_spawner(99010) for c in children)
    if spec is None or spec.type not in MINIGAME_FIGHT_TYPES:
        return False
    if spec.type == 13:
        from tasks.explore.minigames.monument import MonumentSquare

        return bool(MonumentSquare(None, spec).guard_groups())
    return True


def minigame_attacks(spec: Optional[MinigameSpec]) -> bool:
    """A round that cannot be won without striking: a fight, or the moles (24), whose strikes reach what stands by."""
    return minigame_has_fight(spec) or (spec is not None and spec.type == 24)


def team_sweep(func):
    """A sweep switches to the combat squad at most once and back once, at the end of the outermost sweep."""
    @functools.wraps(func)
    def wrapper(self, *args, **kwargs):
        with WorldMinigames.mg_team_scope(self):
            return func(self, *args, **kwargs)

    return wrapper


class WorldMinigames(ExtraMinigameSolversMixin, WorldCollectibles):
    """
    Type-dispatched solver for open-world Exploration Challenges (`探索挑战`).

    Every handler returns `DONE` (verified clear / 3-star achieved), `SKIP` (intentionally skipped,
    e.g. shiny kibo nearby or unsupported type), or `FAILED` (retried later).
    """

    chest_count = 0

    def field_kibo_plates(self):
        """
        Plates of kibo around the character. Inside a running T03 / T29 challenge whose objective is confirmed, the
        plates of its own enemies, and plates without a readable tag, are left out (challenge_plates.py).
        """
        plates = super().field_kibo_plates()
        gate = getattr(self, '_mg_plate_gate', None)
        if plates and gate is not None:
            plates = gate.filter(self, plates)
            self._field_own = gate.own
        return plates

    def field_special_kibo(self):
        """
        A special kibo known near. During a provoked T29 bout (stronghold_provoke.py) it ends the bout at once,
        instead of FieldCombat's steps away and second look.
        """
        special = super().field_special_kibo()
        if special is not None and getattr(self, '_mg_provoked', False):
            from tasks.explore.minigames.camp_boundary import PursuitStopped

            self.control_release()
            raise PursuitStopped(f'special kibo {special} near the provoked bout', 'avoid')
        return special

    @contextmanager
    def _brake_before_landing(self, metres):
        """Stop boosting early for just this approach, preserving stricter flight settings."""
        inherited = 'FLY_DASH_REMAIN' not in vars(self)
        previous = self.FLY_DASH_REMAIN
        try:
            self.FLY_DASH_REMAIN = max(previous, metres)
            yield
        finally:
            if inherited:
                del self.FLY_DASH_REMAIN
            else:
                self.FLY_DASH_REMAIN = previous

    def _cage_approach(self, via, stop):
        """Keep the first approach point inside the cage radius and the actual final waypoint."""
        from tasks.map.route.navmesh import WATER_TAG

        target = stop.target
        if (len(via) < 2 or not target.height or getattr(self, '_last_fly_lip_target', None)
                or target.position != stop.position):
            return via
        # PL20401: after reaching 2.52m, another four intermediate
        # points inside the arrival radius caused a 15m detour away
        # from the cage. Preserve any special movement or change of floor.
        radius = self.route_threshold(stop)
        first = len(via)
        for i in reversed(range(len(via))):
            if math.dist(via[i], stop.position) > radius:
                break
            if hasattr(via[i], 'kind'):
                return via
            first = i
        if first >= len(via) - 1:
            return via
        mesh = getattr(self.nav_walk(target.plane), 'mesh', None)
        if mesh is None or mesh.tags is None or mesh.vertex_y is None:
            return via
        for pos in (*via[first:], stop.position):
            floors = [t for t in mesh.candidates(pos, radius=.4) if mesh.contains(t, pos)]
            if not floors or any(mesh.tags[t] == WATER_TAG or abs(mesh.height(t, pos) - target.height) > 1.25
                                 for t in floors):
                return via
        logger.info(f'T28 pl={target.ref}: approach cage from {via[first]}, skipping {len(via)-first-1} inner points')
        return via[:first + 1]

    def route_start(self, teleport, stop, trapped=False):
        target = getattr(stop, 'target', None)
        if (getattr(target, 'kind', '') == 'minigame' and target.ref == 10191 and target.spawner == 6
                and game_lang() == 'cn' and getattr(teleport, 'id', None) == 1000017
                and self._collect_aerial_pass and self.nav_fly_has_stamina is False
                and target == minigame_spec(10191).to_route_target() and stop.position == target.position):
            # The northern leg already teleported to the verified node.
            # A second nearest-node search would choose the valley below.
            return None if trapped else (teleport, [])
        return super().route_start(teleport, stop, trapped=trapped)

    def route_walk(self, via, stop, threshold=None, height=None):
        target = getattr(stop, 'target', None)
        vars(self).pop('_wind_node_review', None)
        if (getattr(target, 'kind', '') == 'minigame' and target.ref == 10191 and target.spawner == 6
                and game_lang() == 'cn' and self._collect_aerial_pass and self.nav_fly_has_stamina is False
                and threshold is None and height is None and target == minigame_spec(10191).to_route_target()
                and stop.position == target.position):
            from tasks.explore.minigames.stronghold_arrival import brake_touchup
            from tasks.explore.minigames.totem_flight import _stationary
            from tasks.explore.minigames.wind_ledge import upper_flight
            from tasks.map.keywords import Teleport

            node = Teleport.instances.get(1000017)
            here = self.minimap.position
            if (node and node in self.teleports_activated and node in self.world_teleports(100000)
                    and here is not None and math.dist(here, node.landing) <= 2.):
                if via or self.minimap.plane != 100000:
                    return 'stuck'
                here = _stationary(self)
                if here is None or not upper_flight(self, stop, here):
                    return 'stuck'
                logger.info(f'T06 pl=10191: approach the upper island from the northern node at {here}')
                with self._brake_before_landing(80.), brake_touchup(self):
                    result = super().route_walk([], stop, threshold=1.5, height=target.height)
                if result != 'arrive':
                    return result
                from tasks.explore.minigames.wind_ledge import land_on_island

                return land_on_island(self, stop, super().route_walk)
        # 10:53 (wave 7b): the route run arrived with a grid plan ('walk, grid plan of 36s'), so this staged
        # approach was skipped and the direct flight landed below the deck. It plans its own two legs.
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 16 and target.ref == 10222
                and threshold is None and height is None and game_lang() == 'cn'):
            from tasks.explore.minigames.totem_flight import staged_totem_flight

            arrival = staged_totem_flight(self, stop, super().route_walk)
            if arrival is not None:
                return arrival
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 6 and target.ref == 10113
                and game_lang() == 'cn' and threshold is None and height is None):
            from tasks.explore.minigames.wind_contact import checked_by_node, read_lower_tick

            here = self.minimap.position
            at_node = here is not None and math.dist(here, (293.54, -338.08)) <= 2.5
            if checked_by_node(self, stop) or (at_node and read_lower_tick(self) is True):
                # The check is visible at this leg's own teleport. The handler
                # will need another pair here before recording a prior clear.
                self._wind_node_review = stop, time.monotonic()
                logger.info('T06 pl=10113: recheck the lower tent from the current node')
                return 'arrive'
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 29 and target.ref == 20320
                and not via and threshold is None and height is None and game_lang() == 'cn'):
            from tasks.explore.minigames.stronghold_arrival import rock_timeout_approach

            result = rock_timeout_approach(self, stop, super().route_walk)
            if result is not None:
                return result
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 29 and target.ref == 11020
                and not via and height is None and threshold is None and game_lang() == 'cn'):
            from tasks.explore.minigames.stronghold_arrival import brake_touchup
            from tasks.explore.minigames.stronghold_ledge import LEDGE, nest_bank_target

            # Two boosts about 40m from the shelf ended 7.1m and 6m
            # beyond it. The first landing had no route back up.
            if (target.position == stop.position == LEDGE and target.plane == 100000
                    and target == nest_bank_target(self, minigame_spec(11020).to_route_target())):
                with self._brake_before_landing(64.), brake_touchup(self):
                    return super().route_walk(via, stop)
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 29 and target.ref in (11017, 11021)
                and not via and threshold is None and height is None and game_lang() == 'cn'):
            from tasks.explore.minigames.stronghold_arrival import arrival_height, brake_touchup

            landing = arrival_height(self, stop)
            if landing is not None:
                with self._brake_before_landing(80.), brake_touchup(self):
                    if target.ref == 11021:
                        from tasks.explore.minigames.stronghold_arrival import ridge_nest_landing

                        return ridge_nest_landing(self, stop, landing, super().route_walk)
                    return super().route_walk(via, stop, height=landing)
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 29
                and target.ref in (20091, 20094, 20322) and threshold is None and height is None):
            from tasks.explore.minigames.stronghold_arrival import brake_fris, brake_touchup

            # PL20094 boosted 38 m out and landed 11.2 m past the
            # upper shelf in water. PL20322 missed by 20.7 m and 13.3 m.
            if brake_fris(self, stop, via):
                with self._brake_before_landing(80.), brake_touchup(self):
                    return super().route_walk(via, stop)
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 2 and target.ref == 10107
                and threshold is None and height is None and game_lang() == 'cn'):
            from tasks.explore.minigames.race_approach import climb_onto_pad, race_route_target

            # PL10107: walking in, take off from open ground, not from the last point under the overhang
            original = minigame_spec(10107).to_route_target()
            if stop.position == target.position and target != original and target == race_route_target(original):
                return climb_onto_pad(self, stop, via, super().route_walk)
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 2 and target.ref in (10107, 20116)
                and not via and threshold is None and height is None and game_lang() == 'cn'):
            from tasks.explore.minigames.race_approach import brake_at_race_pad

            if brake_at_race_pad(self, stop):
                # PL10107 dashed 44m and 35m out. On PL20116 the last
                # two dashes at 68m and 58m preceded a missed bank.
                with self._brake_before_landing(72. if target.ref == 20116 else 55.):
                    return super().route_walk(via, stop)
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 13 and target.ref == 20389
                and target.plane == 101000 and game_lang() == 'cn'):
            from tasks.explore.minigames.monument_gap import NORTH_PAD, monument_flight

            if target.position == NORTH_PAD:
                if height is not None or threshold is not None or not monument_flight(self, stop, via):
                    return 'stuck'
                with self._brake_before_landing(55.):
                    return super().route_walk(via, stop)
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 13
                and target.ref in (20385, 20386) and target.plane == 101000
                and not via and height is None and threshold is None and game_lang() == 'cn'
                and target == minigame_spec(target.ref).to_route_target() and stop.position == target.position):
            # PL20386: the last two boosts 37 and 27 m out crossed the
            # board between fixes. Allow an unboosted approach and keep
            # the ordinary ground verification and tablet prompts.
            with self._brake_before_landing(55.):
                return super().route_walk(via, stop)
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 31 and target.ref == 20241
                and not via and threshold is None and height is None and target.position == stop.position):
            from tasks.explore.minigames.wumi_shuffle import (
                ridge_approach, ridge_crossing, ridge_landing, ridge_walk_in,
            )
            from tasks.map.route.planner import RouteStop

            pad = ridge_landing(self, stop) if game_lang() == 'cn' else None
            # PL20241: dashing 49.1 m and 24.9 m out carried the landing
            # 6.8 m and 14.2 m past a deck with only 2.4 m of clear margin.
            with self._brake_before_landing(64.):
                logger.info(f'T31 pl={target.ref}: final {self.FLY_DASH_REMAIN:.0f}m without a flight dash')
                if not pad:
                    return super().route_walk(via, stop)
                point, y = pad
                logger.info(f'T31 pl={target.ref}: approach via north bank at {point}, y={y:.1f}')
                result = super().route_walk([], RouteStop(point, 'via'), threshold=2., height=y)
            if result not in ('arrive', 'timeout'):
                return result
            path = ridge_walk_in(self, target, point, y, timed_out=result == 'timeout')
            if not path:
                logger.warning(f'T31 pl={target.ref}: could not verify the drop onto the deck from the bank')
                return 'timeout' if result == 'timeout' else 'stuck'
            mount = self.map_mount
            try:
                self.map_mount = False
                edge = next(i for i, p in enumerate(path) if getattr(p, 'kind', '') == 'drop')
                result = ridge_approach(self, target, path[:edge])
                if result != 'arrive':
                    return result
                first_on_deck = path[edge + 2] if edge + 2 < len(path) else None
                if not ridge_crossing(self, target, path[edge], path[edge + 1], deck_via=first_on_deck):
                    logger.warning('T31 pl=20241: no verified crossing onto the north deck')
                    return 'stuck'
                return super().route_walk(path[edge + 2:], stop)
            finally:
                self.map_mount = mount
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 28
                and threshold is None and height is None):
            from tasks.explore.minigames.cage_route import cage_landing, landed_near_cage, prefer_cage_walk
            from tasks.map.route.planner import RouteStop

            if target.ref in (20398, 20399) and not via and game_lang() == 'cn':
                from tasks.explore.minigames.cage_fris import approach_fris

                result = approach_fris(self, stop, super().route_walk)
                if result is not None:
                    return self._cage_arrival(stop, result)
            pad = None if any(hasattr(p, 'kind') for p in via) else cage_landing(self, stop)
            if pad:
                position, y = pad
                logger.info(f'T28 pl={target.ref}: approach covered cage via {position}, y={y:.1f}')
                # PL11010: the mount still crossed 28.7m in a single
                # slow frame after the former 35m dash cutoff.
                passage = target.ref == 11010 and game_lang() == 'cn'
                with self._brake_before_landing(72.) if passage else nullcontext():
                    result = super().route_walk([], RouteStop(position, 'via'), threshold=2., height=y)
                if result != 'arrive':
                    return result
                if not landed_near_cage(self, target, position, y):
                    return 'stuck'
                # The verified walk-in is short. Do not retain the old bridge
                # route or let another flight shortcut cross the cave roof.
                mount = self.map_mount
                try:
                    self.map_mount = False
                    if passage:
                        from tasks.explore.minigames.cage_route import walk_to_covered_cage

                        return walk_to_covered_cage(self, stop)
                    return super().route_walk([], stop)
                finally:
                    self.map_mount = mount
            if via:
                via = self._cage_approach(via, stop)
                if game_lang() == 'cn' and prefer_cage_walk(self, stop, via):
                    from tasks.explore.minigames.cage_route import walk_waterfall_entry

                    # The 69 m shortcut can strand the player below the
                    # waterfall. Keep the validated ground route for this leg.
                    inherited = 'NAV_FLY' not in vars(self)
                    previous = self.NAV_FLY
                    try:
                        self.NAV_FLY = False
                        logger.info(f'T28 pl={target.ref}: following the upper bank to the cage')
                        return walk_waterfall_entry(self, via, stop, super().route_walk)
                    finally:
                        if inherited:
                            del self.NAV_FLY
                        else:
                            self.NAV_FLY = previous
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 12 and target.ref == 10195
                and threshold is None and height is None and game_lang() == 'cn'):
            from tasks.explore.minigames.camp_marker import CAMP_LOOKOUT

            if target.position == stop.position == CAMP_LOOKOUT:
                with self._brake_before_landing(40.):
                    return super().route_walk(via, stop)
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 12 and target.ref == 20300
                and not via and threshold is None and height is None and game_lang() == 'cn'):
            from tasks.explore.minigames.camps import approach_river_camp

            arrival = approach_river_camp(self, stop, super().route_walk)
            if arrival is not None:
                return arrival
        result = super().route_walk(via, stop, threshold=threshold, height=height)
        if (result == 'arrive' and getattr(target, 'kind', '') == 'minigame' and target.spawner == 6
                and target.ref == 10191 and threshold is None and height is None and game_lang() == 'cn'):
            # 12-16 15:39: the direct flight from the southern node dropped 0.6 m from the sign onto the
            # grass 142 m below (13:09 the same flight reached the island). Fly again from open ground.
            from tasks.explore.minigames.wind_ledge import land_on_island

            return land_on_island(self, stop, super().route_walk)
        if (result == 'timeout' and threshold is None and height is None
                and getattr(target, 'kind', '') == 'minigame' and target.spawner == 12 and target.ref == 20294):
            from tasks.explore.minigames.camps import retry_camp_approach

            return 'arrive' if retry_camp_approach(self, stop) else result
        if result not in ('timeout', 'stuck', 'unreachable'):
            return result
        if (getattr(target, 'kind', '') == 'minigame' and target.spawner == 28
                and threshold is None and height is None):
            return self._cage_arrival(stop, result)
        if (getattr(target, 'kind', '') != 'minigame' or target.spawner != 18
                or threshold is not None or height is not None):
            return result
        from tasks.explore.minigames.flower_music import inland_landing, on_flower_terrace
        from tasks.map.route.planner import RouteStop

        # PL62068 can arrive directly. Only recover a failed approach, from
        # the current position, without replaying the previous route's vias.
        if not self.is_in_main() or self.is_field_combat() or self.appear(POPUP_CONFIRM):
            return result
        pad = inland_landing(self, stop)
        if pad is None:
            return result
        position, y = pad
        logger.info(f'T18 pl={target.ref}: {result}, retry from inland at {position}, y={y:.1f}')
        result = super().route_walk([], RouteStop(position=position, kind='via'), threshold=2., height=y)
        if result != 'arrive':
            return result
        self._mg_dismount()
        if not on_flower_terrace(self, stop):
            return 'stuck'
        last = self._walk_upper_plateau(stop, threshold=1.5, timeout=9.)
        if _mg_arrived(last):
            return 'arrive'
        return last[-1] if isinstance(last, list) and last else 'stuck'

    def _cage_arrival(self, stop, result):
        """
        PL20398 06:19:06: the guards met the walk 3.39 m from its pad, the run timed out while
        fighting. The rescue solver reads the objectives and fights there, it does not need the pad.
        """
        if result not in ('timeout', 'stuck'):
            return result
        here = self.minimap.position
        if here is None or self.minimap.plane != stop.target.plane or math.dist(here, stop.position) > 6.:
            return result
        logger.info(f'T28 pl={stop.target.ref}: {result} {math.dist(here, stop.position):.1f}m from the stop, '
                    f'handing over to the rescue at {here}')
        return 'arrive'

    def route_threshold(self, stop):
        target = getattr(stop, 'target', None)
        if getattr(target, 'kind', '') == 'minigame':
            # PL10236: the solid chest blocked the final walk 2.93m away. The
            # camp solver approaches the lid itself after checking its guards.
            if target.spawner == 12:
                return 3.5
            # The NPC and the cage are solid. Approach the interaction area first, then
            # require the actual dialogue or rescue objective before doing anything there.
            # PL20040: the landing stopped 2.25m from the map marker
            # but within 1.2m of the race sign. The race rechecks its
            # actual entrance and drawer before accepting any start.
            if target.spawner in (2, 26):
                return 2.6
            if target.spawner == 28:
                return 3.6
        return super().route_threshold(stop)

    def _mg_dismount(self) -> None:
        if hasattr(self, 'ensure_on_foot'):
            self.ensure_on_foot()
        elif hasattr(self, 'mount_set') and getattr(self, 'nav_riding', False):
            self.mount_set(False)

    def _mg_settle(self, seconds: float = 1.2) -> None:
        wait = Timer(seconds, count=3).start()
        for _ in self.loop(timeout=max(seconds + 3.0, 5.0)):
            if wait.reached():
                break

    def _mg_diag(self, spec: MinigameSpec, tag: str) -> None:
        """
        Keep the frame of a failed challenge for the developer, log/minigames/<time>_T<type>_pl<id>_<tag>.png, UID
        masked. Only with APC_DEBUG_FRAMES=1 in the environment, see module/base/frames.py.
        """
        if not debug_frames():
            return
        img = getattr(getattr(self, 'device', None), 'image', None)
        if img is None or not isinstance(getattr(img, 'ndim', None), int):
            return
        # The strip of the team names is part of the field, but only while the round runs
        save_frame(img, 'minigames', f'T{spec.type:02d}_pl{spec.id}_{tag}', keep=1000,
                   playing=self._mg_is_challenge_hud())

    def _mg_is_challenge_hud(self) -> bool:
        """True when top-left active challenge HUD (`MG_EXIT` / `MG_CHALLENGE_CHECK`) replaces `MAIN_GOTO_MENU`."""
        img = getattr(getattr(self, 'device', None), 'image', None)
        if img is None or not isinstance(getattr(img, 'ndim', None), int):
            return False
        return bool(
            hasattr(self, 'appear')
            and (
                self.appear(MG_EXIT)
                or self.appear(MG_CHALLENGE_CHECK)
                or self.appear(MG_SUBMAP_CHALLENGE_CHECK)
            )
        )

    def _mg_try_start_intro_drawer(self) -> bool:
        """
        Detect the right-side translucent challenge preview drawer (`奖励条件` / `奖动条30s内收` + bottom-right `开始`)
        opened by clicking `坐骑挑战` / `奇波变身` / etc. and click `MINIGAME_START_BUTTON` to start the challenge.
        """
        img = getattr(getattr(self, 'device', None), 'image', None)
        if img is None or not isinstance(getattr(img, 'ndim', None), int) or self.is_in_main():
            return False
        if self.appear(POPUP_CONFIRM):
            return False
        # The heading above the medal column reads 奖国条件 or 奖防条件 on PL20275.
        # Recognise the actual gold/silver pair and the start button as a single drawer.
        if self.appear(MG_DRAWER_GOLD) and self.appear(MG_DRAWER_SILVER) and self.appear(MG_DRAWER_START):
            return self.appear_then_click(MG_DRAWER_START, interval=2.0)
        reward_hdr = read_minigame_reward_header(img)
        start_lbl = OCR_MINIGAME_START.ocr_single_line(img).replace(' ', '')
        joined = f'{reward_hdr} {start_lbl}'
        if any(bad in joined for bad in FORBIDDEN_DIALOG_WORDS):
            return False
        if (not is_minigame_reward_header(reward_hdr)
                or start_lbl not in ('开始', '开启挑战', '开始挑战', '挑戦開始', '開始')):  # cn-only: holds the JP ones
            return False
        logger.info('Minigame challenge drawer: confirmed condition and start button')
        self.device.click(MINIGAME_START_BUTTON)
        return True

    def _mg_dismiss_intro(self, start_drawer: bool = True) -> None:
        """
        Dismiss any first-time NPC `SKIP` dialogue or multi-page minigame tutorial guide card,
        and click `开始` (`MINIGAME_START_BUTTON`) if the right-side challenge preview drawer opened.
        """
        prev_flag = getattr(self, '_mg_entering_challenge', False)
        self._mg_entering_challenge = True
        started_drawer = False
        try:
            for _ in range(7):
                if hasattr(self, 'handle_story_skip') and self.handle_story_skip(interval=1.0):
                    self._mg_settle(1.0)
                    continue
                if hasattr(self, 'handle_guide_card') and self.handle_guide_card(interval=0.8):
                    self._mg_settle(0.7)
                    continue
                if start_drawer and self._mg_try_start_intro_drawer():
                    started_drawer = True
                    self._mg_settle(2.4)
                    continue
                break
            if started_drawer and not self.is_in_main() and not self._mg_is_challenge_hud():
                # Settle past the 3-2-1 challenge start banner if HUD icons are fading back in
                cd_wait = Timer(2.2, count=3).start()
                for _ in self.loop(timeout=3.5):
                    if self.is_in_main() or self._mg_is_challenge_hud() or cd_wait.reached():
                        break
        finally:
            self._mg_entering_challenge = prev_flag

    def _mg_music_end(self) -> bool:
        """A back press from the staff opens a dedicated pause page, not a generic popup."""
        if self.appear(POPUP_CONFIRM):
            return False
        if self.appear(MG_MUSIC_BLUE) and self.appear(MG_MUSIC_PINK):
            self.device.key_back()
            self._mg_settle(1.0)
        if self.is_in_main() or self.appear(POPUP_CONFIRM):
            return False
        if self.appear(MG_MUSIC_RESUME) and self.appear_then_click(MG_MUSIC_END):
            self._mg_settle(1.2)
            return True
        return False

    def _mg_restart_link(self):
        """
        The cyan 重新挑战 link under the challenge objectives, None if no challenge HUD is up. One objective line
        puts it at y 292 (T13, T08), the two of a rescue (T28) at y 320: search both, aligned at x 27.
        """
        from module.base.button import get_button

        image = getattr(self.device, 'image', None)
        # 21:03 (frames 20389_205904_cl/33, 20398_210523_cl/02): bright scenery behind the HUD read the heading at
        # .79 and the link at .59, and the failed challenges were left running. The link's exact place (x 27,
        # y 292 or 320) is what identifies it; the scores only need to clear the scenery.
        if getattr(image, 'shape', None) != (720, 1280, 3) or not any(
                t.match_template(image, search=t.search, similarity=0.70)
                for t in get_button(MG_SUBMAP_CHALLENGE_CHECK).templates):
            return None
        for template in get_button(MG_SUBMAP_RESTART).templates:
            match = template.match_template(image, search=(16, 282, 140, 372), similarity=0.50)
            if match and 25 <= match.area[0] <= 29 and min(abs(match.area[1] - y) for y in (292, 320)) <= 3:
                return ClickButton(match.area, name='MG_RESTART_LINK')
        return None

    def _mg_hud_left(self) -> bool:
        """The challenge HUD on any of a few fresh frames (one frame can miss it under a skill effect)."""
        if self.is_in_main() and self._mg_restart_link() is not None:
            return True
        if not hasattr(self.device, 'screenshot'):
            return False
        for _ in self.loop(skip_first=True, timeout=Timer(1.5, count=3)):
            if self.is_in_main() and self._mg_restart_link() is not None:
                return True
        return False

    def mg_abandon_challenge(self) -> bool:
        """
        End an unfinished challenge through its own HUD before the route moves on: 重新挑战 opens the 放弃挑战
        dialog, which is confirmed only by its exact title and question. An open challenge with its timer
        running can keep the next one from starting (PL12055 showed no 阅读 right after the T28 rescues
        20398 (12:02, 80 s left) and 20399 (14:12, 137 s left) were left running).

        Returns:
            bool: True if no challenge HUD is up afterwards
        """
        from assets.base.popup.asset import POPUP_CANCEL
        from assets.explore.asset import MG_BOWLING_LEAVE, MG_TILE_RESET_BODY, MG_TILE_RESET_CHECK
        from tasks.explore.minigames.tiles import _tile_reset_dialog

        tapped = confirmed = False
        clear = Timer(1., count=1)
        seen = Timer(3., count=3)
        for _ in self.loop(skip_first=False, timeout=12.):
            if self.is_in_main():
                link = self._mg_restart_link()
                if link is None:
                    if clear.start().reached():
                        if tapped:
                            logger.info('WorldMinigames: unfinished challenge ended through 放弃挑战')
                        return True
                    continue
                clear.clear()
                if confirmed:
                    # 02:01:55 (PL20398, back at the cage): the HUD stayed after the confirmed 放弃挑战. A rescue
                    # starts again by itself inside its trigger; this is a fresh start, not the abandoned run.
                    if seen.start().reached():
                        logger.info('WorldMinigames: 放弃挑战 confirmed, the challenge restarted at its trigger')
                        return True
                    continue
                if self.click_interval(link, interval=2.5):
                    logger.info('WorldMinigames: unfinished challenge on screen, 重新挑战 -> 放弃挑战')
                    tapped = True
                continue
            clear.clear()
            if not tapped or confirmed:
                continue
            if self.appear(POPUP_CONFIRM):
                return False
            if (all(self.appear(a) for a in (MG_TILE_RESET_CHECK, MG_TILE_RESET_BODY, POPUP_CANCEL, MG_BOWLING_LEAVE))
                    and _tile_reset_dialog(self.device.image)):
                self.device.click(MG_BOWLING_LEAVE)
                confirmed = True
        if tapped and not confirmed and not self.is_in_main() and self.appear(POPUP_CANCEL):
            # Our own tap opened a dialog that is not the exact 放弃挑战: close it, never confirm it.
            self.device.click(POPUP_CANCEL)
        logger.warning('WorldMinigames: the unfinished challenge is still on screen')
        return False

    def _mg_safe_exit(self) -> bool:
        """Exit an active minigame or challenge modal cleanly back to `page_main` (zero sleep, zero full-screen OCR)."""
        if self.is_in_main():
            return True
        from tasks.explore.minigames.totem import close_paused_challenge, running

        if running(self):
            self.device.key_back()
            self._mg_settle(1.)
        if close_paused_challenge(self):
            self._mg_settle(1.2)
            if self.is_in_main():
                return True
        music_end = self._mg_music_end()
        if music_end and self.is_in_main():
            return True
        if not music_end and self.close_overlay_to_main(timeout=6.0, settle=0.6):
            return True
        for attempt in range(3):
            if close_paused_challenge(self):
                self._mg_settle(1.2)
                if self.is_in_main():
                    return True
                continue
            if music_end or self.appear(POPUP_CONFIRM):
                # Inspect a pending confirmation before issuing another back press.
                music_end = False
            elif self.appear(MG_CHALLENGE_CHECK) and self.appear_then_click(MG_EXIT):
                self._mg_settle(1.2)
            elif hasattr(self.device, 'key_back'):
                self.device.key_back()
                self._mg_settle(1.2)
            elif hasattr(self.device, 'adb_shell'):
                self.device.adb_shell(['input', 'keyevent', '4'])
                self._mg_settle(1.2)
            if self.is_in_main():
                return True
            if self.appear(MG_MUSIC_RESUME) and self._mg_music_end() and self.is_in_main():
                return True
            # Only inspect compact dialog text when a confirmation dialog is actually present
            has_confirm = hasattr(self, 'appear') and self.appear(POPUP_CONFIRM)
            rows = OCR_MG_DIALOG.detect_and_ocr(self.device.image) if (has_confirm or attempt > 0) else []
            joined = ''.join(''.join(str(r.ocr_text or '').split()) for r in rows)
            if (has_confirm or rows) and (
                any(bad in joined for bad in FORBIDDEN_DIALOG_WORDS) or not _CHALLENGE_EXIT_RE.search(joined)
            ):
                logger.warning('Minigame exit: unrecognised or protected dialog, refusing to confirm')
                # Dismiss it with 取消/Cancel if there is one, never with 确认/退出: leaving it open just
                # cascades into more stuck overlay-close attempts, but confirming it can log the account out.
                for r in rows:
                    if str(r.ocr_text or '').replace(' ', '') in (*variants('取消'), 'Cancel'):
                        self.device.click(r.button)
                        self._mg_settle(1.0)
                        break
                break
            if not (has_confirm and self.appear_then_click(POPUP_CONFIRM)):
                for r in rows:
                    txt = str(r.ocr_text or '').replace(' ', '')
                    if txt in EXIT_CONFIRM_WORDS:
                        self.device.click(r.button)
                        break
            self._mg_settle(1.2)
            if self.is_in_main():
                return True
        self.ui_goto_main()
        return self.is_in_main()

    def _mg_dead_reckon_to(
        self,
        pos_3d: tuple[float, float, float],
        speed: str = 'run',
        speed_mps: float = 8.2,
    ) -> bool:
        """
        Move between 3D sub-objects when an active transformation/challenge HUD (`MG_EXIT` / `MG_CHALLENGE_CHECK`)
        temporarily replaces `MAIN_GOTO_MENU` and hides the top-left minimap (so `goto()` cannot read minimap).
        """
        cur = getattr(self, '_mg_dr_pos', None)
        if cur is None or not hasattr(self, 'joystick'):
            return False
        tx, tz, _ty = pos_3d
        dist = math.hypot(tx - cur[0], tz - cur[1])
        if dist <= 0.8:
            self._mg_dr_pos = (tx, tz)
            return True
        target_deg = math.degrees(math.atan2(tx - cur[0], tz - cur[1])) % 360.0
        cur_cam = getattr(self, '_mg_dr_cam', None)
        if cur_cam is not None and hasattr(self.joystick, 'camera_turn'):
            delta = ((target_deg - cur_cam + 180.0) % 360.0) - 180.0
            if abs(delta) >= 4.0:
                # What it really turned in the rounds played so far. The plain angle waits for a round to show it
                self.joystick.camera_turn(max(-126., min(126., delta * 1.4)))
                self._mg_settle(0.25)
            self._mg_dr_cam = target_deg
            joy_deg = 0.0
        else:
            joy_deg = target_deg
        eff_mps = speed_mps if speed != 'walk' else 3.6
        hold_s = min(max(dist / max(eff_mps, 1.5), 0.25), 7.5)
        if hasattr(self.device, 'stuck_record_clear'):
            self.device.stuck_record_clear()
        with self.joystick:
            self.joystick.hold(joy_deg, hold_s, run=(speed != 'walk'))
        self.device.screenshot()
        self._mg_dr_pos = (tx, tz)
        return True

    def _mg_target_above_ground(self, plane: int, tx: float, tz: float, ty: float) -> Optional[float]:
        """
        Return target height above the lowest surrounding walkable floor (`radius=6.0m` with clamped
        triangle vertex heights so 5-6m wide stone pillars like `T17 PL=62061` detect the `145.0m`
        ground floor surrounding their base).
        """
        if not ty or not hasattr(self, 'nav_walk'):
            return None
        has_ctx = getattr(self, '_has_nav_context', None)
        if callable(has_ctx) and not has_ctx():
            return None
        try:
            walk = self.nav_walk(plane)
            mesh = getattr(walk, 'mesh', None) if walk is not None else None
            if mesh is None:
                return None
            has_vy = getattr(mesh, 'vertex_y', None) is not None and hasattr(mesh, 'triangles')
            ys = []
            for tr in mesh.candidates((tx, tz), radius=6.0):
                hy = float(mesh.height(tr, (tx, tz)))
                if has_vy:
                    vy = mesh.vertex_y[mesh.triangles[tr]]
                    hy = min(max(hy, float(vy.min())), float(vy.max()))
                ys.append(hy)
            if not ys:
                return None
            lower = [y for y in ys if y < float(ty) - 2.5]
            if lower:
                return float(ty) - min(lower)
            below = [y for y in ys if y <= float(ty) + 2.5]
            gy = max(below) if below else min(ys)
            return float(ty) - gy
        except Exception:
            return None

    def _mg_target_above_surface(self, plane: int, tx: float, tz: float, ty: float) -> Optional[float]:
        """
        Return height of `(tx, tz, ty)` above the nearest walkable surface directly underneath it (`radius=2.5m`).
        Ground-level trail flowers (`T06 PL=10112`) on a mountain road above a deep cave return `~0.0m` so
        they sprint continuously on foot instead of taking off and dismounting on every flower.
        """
        if not ty or not hasattr(self, 'nav_walk'):
            return None
        has_ctx = getattr(self, '_has_nav_context', None)
        if callable(has_ctx) and not has_ctx():
            return None
        try:
            walk = self.nav_walk(plane)
            mesh = getattr(walk, 'mesh', None) if walk is not None else None
            if mesh is None:
                return None
            ys = [float(mesh.height(tr, (tx, tz))) for tr in mesh.candidates((tx, tz), radius=2.5)]
            if not ys:
                return None
            below = [y for y in ys if y <= float(ty) + 2.5]
            gy = max(below) if below else min(ys)
            return float(ty) - gy
        except Exception:
            return None

    def _mg_climb_upper_platform_if_needed(
        self,
        spec: MinigameSpec,
        pos_3d: tuple[float, float, float],
        threshold: float = 1.25,
    ) -> bool:
        """
        When no world interact row appears on an open-air elevated platform/ledge (`above > 2.2m`, e.g.
        `T17 PL=62061` at `y=161.5m` over `145.0m` ground after a drop-land near the rim falsely set
        `nav_height = 161.5`), reset `nav_height` to the lower ground layer and fly cleanly onto `pos_3d`.
        Never flies onto under-roof cliff alcoves (`nav_has_roof_above == True`, e.g. `T21 PL=10149`).
        """
        if spec.forbid_fly or not self.collectible_flight_enabled(spec.plane) or not hasattr(self, '_goto_fly'):
            return False
        tx, tz, ty = pos_3d
        if spec.type == 21:
            from tasks.explore.minigames.photo import approach_terrace, on_platform

            terrace = approach_terrace(self, spec, pos_3d)
            if terrace is not None:
                return terrace
            if on_platform(self, spec, pos_3d):
                logger.info(f'T21 pl={spec.id}: already on the beam layer, skipping a second flight')
                return False
        if hasattr(self, 'nav_has_roof_above') and self.nav_has_roof_above(spec.plane, (tx, tz), ty):
            return False
        above = self._mg_target_above_ground(spec.plane, tx, tz, ty)
        if above is None or above <= 2.2:
            return False
        here = getattr(getattr(self, 'minimap', None), 'position', None)
        lower_y = float(ty) - float(above)
        if hasattr(self, 'nav_height_set') and here is not None:
            self.nav_height_set(lower_y, here)
        else:
            self.nav_height = lower_y
        logger.info(
            f'Minigame T{spec.type:02d} pl={spec.id}: no row on lower layer, flying +{above:.1f}m onto upper platform'
        )
        fly_res = self._goto_fly(Waypoint((tx, tz), threshold=max(threshold, 1.25), height=ty), end=True)
        self._mg_dismount()
        return bool(fly_res == ['arrive'] or fly_res is True)

    def _mg_move_to(
        self,
        plane: int,
        pos_3d: tuple[float, float, float],
        threshold: float = 1.8,
        allow_fly: bool = True,
        speed: str = 'run',
        timeout: float = 25.0,
        end_fly: bool = True,
    ) -> bool:
        """Navigate to a sub-object `(x, z, y)` inside the active challenge area."""
        has_live_device = isinstance(getattr(getattr(getattr(self, 'device', None), 'image', None), 'ndim', None), int)
        if has_live_device and not self.is_in_main():
            self._mg_dismiss_intro(start_drawer=True)
            if not self.is_in_main():
                if self._mg_is_challenge_hud():
                    mps = float(getattr(self, '_mg_dr_speed_mps', 8.5) or 8.5)
                    return self._mg_dead_reckon_to(pos_3d, speed=speed, speed_mps=mps)
                logger.warning(
                    f'WorldMinigames: refusing goto({pos_3d[:2]}) while non-main overlay is open; aborting move'
                )
                return False
        tx, tz, ty = pos_3d
        here = getattr(getattr(self, 'minimap', None), 'position', None)
        dist = math.dist(here, (tx, tz)) if here is not None else 999.0
        if has_live_device and dist <= threshold and hasattr(self.minimap, 'update'):
            # A dismount or a delayed release can move several metres after the route's last
            # 'arrive'. Never skip an approach solely on the tracker's cached coordinates.
            self.device.screenshot()
            if not self.is_in_main():
                return False
            fix = self.minimap.update(self.device.image, rotation=False)
            if fix.position is None or fix.similarity < 0.68 or fix.inlier < 0.42:
                return False
            dist = math.dist(fix.position, (tx, tz))
        above_ground = self._mg_target_above_ground(plane, tx, tz, ty)
        here_y = getattr(self, 'nav_height', None)
        if here_y is not None and ty:
            need_climb = float(ty) > float(here_y) + 3.0
        else:
            need_climb = bool(dist > threshold and above_ground is not None and above_ground > 3.0)
        if dist <= threshold and not need_climb:
            return True
        if allow_fly and (dist > 22.0 or need_climb) and self.collectible_flight_enabled(plane) and hasattr(
            self, '_goto_fly'
        ):
            fly_res = self._goto_fly(
                Waypoint((tx, tz), threshold=threshold, height=ty, precise=True), end=end_fly
            )
            if _mg_arrived(fly_res):
                return True
            if fly_res == ['unreachable']:
                return False
        if not allow_fly and getattr(self, 'nav_flying', False):
            self._mg_dismount()
        wp = Waypoint((tx, tz), threshold=threshold, height=ty or None, speed=speed, timeout=timeout, precise=True)
        use_nudge = hasattr(self, '_nudge_goto') and speed == 'walk' and dist <= 8.0
        prev_nav_fly = getattr(self, 'NAV_FLY', True)
        if not allow_fly:
            self.NAV_FLY = False
        try:
            if use_nudge:
                return _mg_arrived(self._nudge_goto(wp))
            return _mg_arrived(self.goto_no_chest_detour(wp))
        finally:
            if not allow_fly:
                self.NAV_FLY = prev_nav_fly

    def _mg_open_chest_at(self, spec: MinigameSpec, chest_pos: tuple[float, float, float]) -> str:
        """Move directly to a challenge's reward chest `(x, z, y)` and open it cleanly."""
        from tasks.chest.indicator import chest_indicators
        from tasks.map.route.planner import RouteStop
        from tasks.map.route.target import RouteTarget

        here = getattr(getattr(self, 'minimap', None), 'position', None)
        here_y = getattr(self, 'nav_height', None)
        same_layer_close = bool(
            here is not None
            and math.dist(here, chest_pos[:2]) <= 6.0
            and (here_y is None or not chest_pos[2] or abs(float(chest_pos[2]) - float(here_y)) <= 3.0)
        )
        self._mg_move_to(
            spec.plane,
            chest_pos,
            threshold=1.0 if same_layer_close else 1.2,
            allow_fly=False if same_layer_close else (not spec.forbid_fly),
            speed='walk' if same_layer_close else 'run',
            timeout=30.0,
        )
        self._mg_dismount()
        opened = self.interact_until_gone(
            CHEST_INTERACTIONS,
            wait=self.CHEST_ROW_WAIT,
            taps=self.CHEST_TAPS,
            retap=self.CHEST_RETAP,
        )
        if opened:
            self.chest_count += 1
            if not self.is_in_main():
                self.close_overlay_to_main(timeout=10.0, settle=0.8)
            return DONE
        scan_r = 2.6 if spec.type == 17 else 18.0
        near_ch = self.harvest_nearby_chests(anchor_pos=chest_pos[:2], max_chests=2, radius=scan_r, look_around=True)
        if near_ch > 0:
            # harvest_nearby_chests increments chest_count for each interaction itself.
            return DONE
        has_live_img = isinstance(getattr(getattr(getattr(self, 'device', None), 'image', None), 'ndim', None), int)
        max_ind_d = 3 if spec.type == 17 else 15
        near_inds = (
            [i for i in chest_indicators(self) if not i.distance or i.distance <= max_ind_d or i.side == 'up']
            if has_live_img else []
        )
        if near_inds and hasattr(self, 'chest_open'):
            c_tgt = RouteTarget(
                (chest_pos[0], chest_pos[1]),
                'chest',
                0,
                50030,
                spec.plane,
                height=chest_pos[2],
                region=spec.region,
            )
            before_cnt = self.chest_count
            if self.chest_open(RouteStop(position=(chest_pos[0], chest_pos[1]), kind='chest', target=c_tgt)) == DONE:
                if self.chest_count > before_cnt:
                    return DONE
                logger.warning(
                    f'Minigame T{spec.type:02d} pl={spec.id}: chest_open returned DONE with 0 chests opened, FAILED'
                )
            return FAILED
        return FAILED

    def _mg_claim_all_rewards(self, spec: MinigameSpec, require_chest: bool = False) -> str:
        """
        Claim ALL static and dynamically spawned reward chests (1★/2★/3★ finish-line chests and
        completion-spawned golden/sacred chests) for `spec` with `chest_detour=True` so zero
        minigame rewards are ever left unopened.
        """
        if not self.is_in_main():
            self._mg_safe_exit()
        self._mg_settle(1.0)

        if spec.is_three_star:
            from tasks.explore.minigames.rewards import claim_scored_rewards

            return claim_scored_rewards(self, spec)

        chest_objs = list(spec.objects_by_spawner(50040, 50030, 50033, 50020, 50010, 50000))
        here = getattr(getattr(self, 'minimap', None), 'position', None)
        if here is not None and len(chest_objs) > 1:
            chest_objs.sort(key=lambda o: math.dist(here, spec.object_world_pos(o)[:2]))

        opened_any = False
        for obj in chest_objs:
            cpos = spec.object_world_pos(obj)
            res = self._mg_open_chest_at(spec, cpos)
            if res == DONE:
                opened_any = True

        extra_r = 2.6 if spec.type == 17 else 25.0
        extra = self.harvest_nearby_chests(
            anchor_pos=spec.pos[:2] if spec.type == 17 else None,
            max_chests=1 if spec.type == 17 else 3,
            radius=extra_r,
            look_around=not opened_any,
        )
        if extra > 0:
            opened_any = True
            logger.info(f'Minigame T{spec.type:02d} pl={spec.id}: claimed {extra} HUD reward chest(s)')

        if require_chest or chest_objs:
            if opened_any:
                return DONE
            if not chest_objs:
                return self._mg_open_chest_at(spec, spec.pos)
            return FAILED
        return DONE

    def _mg_trigger_prompt(
        self,
        spec: MinigameSpec,
        keywords: Iterable[str] = SAFE_TRIGGER_WORDS,
        wait_s: float = 2.5,
    ) -> Optional[str]:
        """Wait for a safe interact row at the minigame anchor and click it once."""
        wait = Timer(wait_s, count=4).start()
        for _ in self.loop(timeout=wait_s + 4.0):
            if not self.is_in_main():
                return 'overlay'
            hit = find_safe_interact_row(self.device.image, keywords=keywords)
            if hit is not None:
                txt, btn = hit
                logger.info(f'Minigame T{spec.type:02d} pl={spec.id}: clicking trigger {txt!r}')
                self.device.click(btn)
                return txt
            if wait.reached():
                break
        return None

    # ------------------------------------------------------------------
    # Tier 0: High-volume data-guided exploration challenges (130+ total)
    # ------------------------------------------------------------------

    def solve_t12_guarded_chest(self, spec: MinigameSpec) -> str:
        """T12 守卫金质宝箱."""
        from tasks.explore.minigames.camps import clear_camp

        return clear_camp(self, spec)

    def _mg_sprint_batch(
        self,
        plane: int,
        batch: list[tuple[tuple[float, float, float], float]],
        timeout: float = 25.0,
    ) -> bool:
        """
        Sprint through consecutive ground checkpoints as a single multi-waypoint `goto_no_chest_detour`
        pass (`end=False` on intermediate nodes inside `goto()`) so timed flower/grass trails never waste
        2-3s braking to a stop at every intermediate node. Falls back to `_mg_move_to` on minimal stubs.
        """
        if not batch:
            return True
        can_multi = 'goto_no_chest_detour' in self.__dict__ or (
            '_mg_move_to' not in self.__dict__
            and hasattr(self, 'goto_no_chest_detour')
            and hasattr(getattr(self, 'device', None), 'screenshot_interval_set')
        )
        if len(batch) >= 2 and can_multi:
            wps = [
                Waypoint((p[0], p[1]), threshold=th, height=p[2] or None, speed='run', timeout=timeout, precise=True)
                for p, th in batch
            ]
            prev_nav_fly = getattr(self, 'NAV_FLY', True)
            self.NAV_FLY = False
            try:
                return _mg_arrived(self.goto_no_chest_detour(wps))
            finally:
                self.NAV_FLY = prev_nav_fly
        for pos, th in batch:
            if not self._mg_move_to(plane, pos, threshold=th, allow_fly=False, speed='run', timeout=timeout):
                return False
        return True

    def solve_t11_pointing_grass(self, spec: MinigameSpec) -> str:
        """
        Type 11 (`指路草引路`, 32 instances):
        Touch `6021150` (`world_interaction:1004` 7.5m proximity trigger), follow intermediate `30060` ->
        `6040730` trail checkpoints in `obj.idx` order so curved paths never bypass intermediate triggers,
        and open the spawned `50030 金质宝箱`.
        """
        from tasks.combat.field import FIGHT_KIBO

        self._mg_dismount()
        grass = spec.objects_by_spawner(6021150)
        if grass:
            g_pos = spec.object_world_pos(grass[0])
            self._mg_move_to(spec.plane, g_pos, threshold=1.05, allow_fly=False, speed='walk', timeout=10.0)
        else:
            g_pos = spec.pos
        t11_kws = ('指路草', '调查', '触碰', '互动', '查看')
        if spec.id == 20261 and game_lang() == 'cn':
            from tasks.explore.minigames.grass_marker import investigate_or_verify

            trig = investigate_or_verify(self, spec)
            if trig is not True:
                return trig
        else:
            trig = self._mg_trigger_prompt(spec, keywords=t11_kws, wait_s=2.0)
        if trig is None and grass and not self._mg_is_challenge_hud():
            # The prompt needs the 7.5 m trigger ring and a facing: close in and look at the grass again.
            self._mg_move_to(spec.plane, g_pos, threshold=0.5, allow_fly=False, speed='walk', timeout=6.0)
            self._t21_face_beam(spec, g_pos)
            trig = self._mg_trigger_prompt(spec, keywords=t11_kws, wait_s=3.0)
        if trig is None and grass and grass[0].tag == 'qikbo':
            if hasattr(self, 'follower_set') and (
                hasattr(self.device, 'screenshot') or 'follower_set' in self.__dict__
            ):
                if self.follower_set(True) is False:
                    return SKIP
            if hasattr(self, '_aim_at_puzzle_target'):
                self._aim_at_puzzle_target(SimpleNamespace(position=(g_pos[0], g_pos[1])))
            if hasattr(self.device, 'click'):
                self.device.click(FIGHT_KIBO)
        self._mg_settle(0.5)
        if not self.is_in_main():
            self.close_overlay_to_main(timeout=8.0, settle=0.6)
        if trig is None and not self._mg_is_challenge_hud():
            logger.warning(f'T11 pl={spec.id}: the grass never answered, not following a trail that does not exist')
            self._mg_diag(spec, 'no_trigger')
            return FAILED

        waypoints = sorted(spec.objects_by_spawner(30060, 6040730), key=lambda o: o.idx)
        batch: list[tuple[tuple[float, float, float], float]] = []
        prev_pt = g_pos
        for idx_w, node in enumerate(waypoints):
            npos = spec.object_world_pos(node)
            step_dist = math.hypot(npos[0] - prev_pt[0], npos[1] - prev_pt[1])
            dy = npos[2] - prev_pt[2]
            above = self._mg_target_above_ground(spec.plane, npos[0], npos[1], npos[2])
            need_air = bool(
                not spec.forbid_fly
                and ((above is not None and above > 3.5) or dy > 4.0 or step_dist > 55.0)
            )
            is_last = idx_w == len(waypoints) - 1
            th = 1.4 if is_last else 2.2
            if need_air:
                if batch:
                    if not self._mg_sprint_batch(spec.plane, batch, timeout=18.0):
                        return FAILED
                    batch.clear()
                if not self._mg_move_to(
                    spec.plane, npos, threshold=th, allow_fly=True, speed='run', timeout=22.0, end_fly=is_last
                ):
                    return FAILED
            else:
                batch.append((npos, th))
            prev_pt = npos
        if batch and not self._mg_sprint_batch(spec.plane, batch, timeout=20.0):
            return FAILED

        if not spec.objects_by_spawner(50030, 50040, 50010):
            return FAILED
        return self._mg_claim_all_rewards(spec, require_chest=True)

    def solve_t06_wind_chime(self, spec: MinigameSpec) -> str:
        """T06 风铃草. Check the activation and follow the melody's actual flower positions."""
        from tasks.combat.field import FIGHT_KIBO
        from tasks.explore.minigames.wind_chime import ENTRY_ROWS, flowers, run_trail, start_trail

        starters = spec.objects_by_spawner(6021220)
        trail = flowers(spec)
        if len(starters) != 1 or not trail or len(spec.objects_by_spawner(50030)) != 1:
            return SKIP
        start = spec.object_world_pos(starters[0])
        tracked = hasattr(self.device, 'screenshot') and hasattr(self.minimap, 'update')
        self._mg_dismount()
        if tracked:
            result = start_trail(self, spec, starters[0])
            if result is not True:
                return result
            result = run_trail(self, spec, start, trail)
            if result != 'fight':
                return result
            # Fight back only what attacks (provoke=False), never a kibo standing by; then read the sign again.
            fight = self.field_fight(provoke=False, timeout=150, shiny_action='abort')
            logger.info(f'T06 pl={spec.id}: fight at the sign: {fight}')
            if fight != 'win':
                return FAILED
            self._mg_settle(1.)
            if self.is_flying() or self.is_mounted():
                self._mg_dismount()
            result = start_trail(self, spec, starters[0])
            if result is not True:
                return result
            result = run_trail(self, spec, start, trail)
            return FAILED if result == 'fight' else result
        # Without a live tracker, keep the same ordered batch interface as the other trails.
        if hasattr(self.device, 'screenshot') or 'follower_set' in self.__dict__:
            if self.follower_set(True) is False:
                return SKIP
        if not self._mg_move_to(spec.plane, start, threshold=1.4, allow_fly=False, speed='walk', timeout=10.):
            return FAILED
        self._mg_face_nearby(start)
        trig = self._mg_trigger_prompt(spec, keywords=ENTRY_ROWS, wait_s=2.5)
        if trig is None:
            self._mg_move_to(spec.plane, start, threshold=.85, allow_fly=False, speed='walk', timeout=6.)
            self._mg_face_nearby(start)
            trig = self._mg_trigger_prompt(spec, keywords=ENTRY_ROWS, wait_s=2.0)
        if trig is None and starters[0].tag == 'qikbo':
            self._aim_at_puzzle_target(SimpleNamespace(position=start[:2]))
            self.device.click(FIGHT_KIBO)
            self._mg_settle(1.2)
            trig = self._mg_trigger_prompt(spec, keywords=ENTRY_ROWS, wait_s=3.5)
        if trig == 'overlay' or (trig is None and not self._mg_is_challenge_hud()):
            logger.info(f'T06 pl={spec.id}: wind chime did not answer')
            self._mg_diag(spec, 'no_trigger')
            return FAILED
        mount = self.map_mount
        try:
            self.map_mount = False
            if not self._mg_sprint_batch(spec.plane, [(point, 1.45) for point in trail], timeout=12.):
                return FAILED
        finally:
            self.map_mount = mount
        return self._mg_claim_all_rewards(spec, require_chest=True)

    def solve_t08_one_stroke_tiles(self, spec: MinigameSpec) -> str:
        """
        Type 8 (`巡灵踏板` / `播种`, 7 instances):
        Compute an exact path via `solve_t08_tile_walk` (respecting `entry` start tile, `double` 2-pass
        tiles `8001520`, and `transmit_*` warp pairs), walk every step without repeating single-pass tiles,
        and claim the `50030 金质宝箱`.
        """
        path_wps = solve_t08_tile_walk(spec)
        if not path_wps:
            logger.warning(f'T08 pl={spec.id}: no valid tile path found')
            return FAILED
        from tasks.explore.minigames.tiles import TileWalk, claim_tile_chest

        self._mg_dismount()
        if claim_tile_chest(self, spec, resume=True):
            return DONE
        if not TileWalk(self, spec).walk(path_wps):
            return FAILED
        self._mg_settle(1.5)
        return DONE if claim_tile_chest(self, spec) else FAILED

    def solve_t29_guarded_cage(self, spec: MinigameSpec) -> str:
        """奇波群落. A wild egg and the challenge treasure can share the same nest."""
        from tasks.explore.minigames.stronghold import clear_stronghold

        return clear_stronghold(self, spec)

    def _t17_wait_for_spawned_guardians(self, wait_s: float = 2.8) -> bool:
        """
        Poll up to `wait_s` after triggering a `6021400` seal to check whether hostile guardians
        actually spawned before invoking `field_fight`, preventing blind `WALK_SPIRAL` sprints off
        elevated pillars (`PL=62061`) or out of unlocked chambers (`PL=62056`) when no enemies exist.
        """
        if 'field_fight' in self.__dict__:
            return True
        img = getattr(getattr(self, 'device', None), 'image', None)
        if img is None or not isinstance(getattr(img, 'ndim', None), int):
            return False
        from tasks.combat.boss_catch import boss_active_layer_ratio, boss_hp_ratio
        from tasks.combat.enemy import enemy_bars
        from tasks.combat.field import FIGHT_LOCKON

        wait = Timer(wait_s, count=3).start()
        lock_tapped = False
        for _ in self.loop(timeout=wait_s + 3.0):
            if hasattr(self, 'field_special_kibo') and self.field_special_kibo() is not None:
                return True
            if not self.is_in_main():
                if wait.reached():
                    break
                continue
            cur = self.device.image
            if (
                enemy_bars(cur)
                or (hasattr(self, 'is_auto_fighting') and self.is_auto_fighting())
                or (hasattr(self, 'is_combo') and self.is_combo())
                or boss_hp_ratio(cur) is not None
                or boss_active_layer_ratio(cur) is not None
            ):
                return True
            if (
                not lock_tapped
                and hasattr(self, 'field_tap')
                and not (hasattr(self, 'field_kibo_plates') and self.field_kibo_plates())
            ):
                lock_tapped = True
                self.field_tap(FIGHT_LOCKON)
            if wait.reached():
                break
        return False

    def solve_t17_sacred_chest(self, spec: MinigameSpec) -> str:
        """
        Type 17 (`神圣宝箱`, 12 instances):
        Every `T17` pairs `50040 神圣宝箱` (`btnName='神圣宝箱'`) with `6021400` (`tag='lock'`, `'调查'`).
        If the chest is already unsealed (`神圣宝箱` / `开启宝箱`), open it directly; otherwise trigger the
        `6021400` seal (`'调查'`), fight only if guardians actually spawn (never blind `provoke=True` sprints
        off elevated pillars or out of unlocked chambers), and open `50040 神圣宝箱`.
        """
        self._mg_dismount()
        locks = spec.objects_by_spawner(6021400)
        chests = spec.objects_by_spawner(50040)
        anchor = spec.object_world_pos(locks[0]) if locks else (
            spec.object_world_pos(chests[0]) if chests else spec.pos
        )
        # `6021400` (`world_interaction:1004`, `'调查'`) requires `<= 1.15m` range and facing into `0#225`:
        # approach to `threshold=1.05` and align facing onto `anchor` so `'调查'` surfaces reliably.
        self._mg_move_to(spec.plane, anchor, threshold=1.05, allow_fly=not spec.forbid_fly, timeout=25.0)
        self._mg_dismount()
        self._t21_face_beam(spec, anchor)
        if (
            hasattr(self, 'interact_row')
            and hasattr(self.device, 'stuck_record_add')
            and self.interact_row(CHEST_INTERACTIONS) is not None
        ):
            return self._mg_claim_all_rewards(spec, require_chest=True)
        t17_kws = (
            '神圣宝箱', '开启宝箱', '宝箱', '调查', '解除', '解锁',
            '开启挑战', '挑战', '触碰', '互动', '查看',
        )
        lock_trig = self._mg_trigger_prompt(spec, keywords=t17_kws, wait_s=5.0)
        if lock_trig is None:
            self._mg_move_to(spec.plane, anchor, threshold=0.85, allow_fly=False, speed='walk', timeout=6.0)
            self._t21_face_beam(spec, anchor)
            lock_trig = self._mg_trigger_prompt(spec, keywords=t17_kws, wait_s=3.5)
        if lock_trig is None and self._mg_climb_upper_platform_if_needed(spec, anchor, threshold=1.15):
            self._t21_face_beam(spec, anchor)
            if (
                hasattr(self, 'interact_row')
                and hasattr(self.device, 'stuck_record_add')
                and self.interact_row(CHEST_INTERACTIONS) is not None
            ):
                return self._mg_claim_all_rewards(spec, require_chest=True)
            lock_trig = self._mg_trigger_prompt(spec, keywords=t17_kws, wait_s=5.0)
        if lock_trig is not None and '宝箱' in lock_trig:
            self._mg_settle(1.0)
            if not self.is_in_main():
                self.close_overlay_to_main(timeout=8.0, settle=0.6)
            return self._mg_claim_all_rewards(spec, require_chest=True)
        if lock_trig is not None:
            self._mg_settle(1.5)
            if not self.is_in_main():
                self._mg_dismiss_intro(start_drawer=True)
            if not self.is_in_main():
                self.close_overlay_to_main(timeout=6.0, settle=0.5)
        else:
            res = self._mg_claim_all_rewards(spec, require_chest=True)
            if res == DONE:
                return DONE
        if hasattr(self, 'field_special_kibo') and self.field_special_kibo() is not None:
            return SKIP
        if self._t17_wait_for_spawned_guardians(wait_s=2.8):
            fight_res = self.field_fight(provoke=False, timeout=100, shiny_action='abort')
            if fight_res in FIELD_REFUSED:
                return SKIP
            if fight_res in ('retreat', 'timeout'):
                return FAILED
            self._mg_settle(1.2)
            if not self.is_in_main():
                self.close_overlay_to_main(timeout=8.0, settle=0.6)
        return self._mg_claim_all_rewards(spec, require_chest=True)

    def solve_t03_enemy_camp(self, spec: MinigameSpec) -> str:
        """T03 苏亚净化."""
        from tasks.explore.minigames.camps import clear_camp

        return clear_camp(self, spec)

    def field_far_walk(self, bars):
        """Consume an unsafe camp pursuit frame without falling through to an attack."""
        pursuit = getattr(self, '_mg_camp_pursuit', None)
        if pursuit is not None and pursuit.hold(self, bars):
            return True
        spec = getattr(self, '_mg_purification', None)
        if spec is not None and spec.type == 3:
            from tasks.explore.minigames.camps import hold_purification_step

            if hold_purification_step(self, spec, bars):
                self.control_release()
                return True
        return super().field_far_walk(bars)

    def solve_t04_thunder_gate(self, spec: MinigameSpec) -> str:
        """The two 6021130 gates are the endpoints. 6021131 is an interaction helper, not the exit."""
        gates = spec.objects_by_tag('GATE0', 'GATE1')
        if len(gates) != 2:
            return FAILED
        here = self.minimap.position or spec.pos[:2]
        entry, exit_pos = sorted((spec.object_world_pos(o) for o in gates), key=lambda p: math.dist(here, p[:2]))
        if not self._mg_move_to(spec.plane, entry, threshold=2.2, allow_fly=True, timeout=22.0):
            return FAILED
        self._mg_dismount()
        if spec.objects_by_spawner(99010, 99016):
            if self.field_special_kibo() is not None:
                return SKIP
            if self.field_fight(provoke=True, timeout=80, shiny_action='abort') in FIELD_REFUSED:
                return SKIP
            if not self._mg_move_to(spec.plane, entry, threshold=2.2, allow_fly=False, timeout=15.0):
                return FAILED
        self._aim_at_puzzle_target(SimpleNamespace(position=entry[:2]))
        self._try_puzzle_grid_slots(f'T04 pl={spec.id}', element='雷', single_shot=True)
        self._mg_settle(1.2)
        # playable_type[4].isShowOnMap is false. A clean minimap at the anchor proves nothing.
        # Only accept a fresh fix at the opposite gate without navigating there ourselves.
        entered = False
        hits = 0
        for _ in self.loop(skip_first=False, timeout=15.0):
            if not self.is_in_main():
                hits = 0
                continue
            fix = self.minimap.update(self.device.image, rotation=False)
            if fix.position is None:
                hits = 0
                continue
            if math.dist(fix.position, exit_pos[:2]) <= 10.0:
                hits += 1
                if hits >= 2:
                    logger.info(f'T04 pl={spec.id}: confirmed transfer to the opposite gate')
                    return self._mg_claim_all_rewards(spec, require_chest=False)
                continue
            hits = 0
            if not entered and math.dist(fix.position, entry[:2]) <= 4.0:
                entered = True
                if not self._mg_trigger_prompt(spec, keywords=('传送', '进入石门'), wait_s=1.5):
                    self._mg_move_to(spec.plane, entry, threshold=0.65, speed='walk', allow_fly=False, timeout=5.0)
        return FAILED

    def _t21_read_view_index(self) -> Optional[int]:
        img = getattr(getattr(self, 'device', None), 'image', None)
        if img is None or not isinstance(getattr(img, 'ndim', None), int):
            return None
        txt = OCR_SCENIC_VIEW.ocr_single_line(img).replace(' ', '')
        m = _VIEW_IDX_RE.fullmatch(txt)
        return int(m.group(1)) if m else None

    def _t21_select_view(self, wanted: int, total: int) -> bool:
        """Check the actual view before and after each arrow tap. A swallowed tap advances nothing."""
        for attempt in range(total + 1):
            current = None
            for _ in self.loop(timeout=Timer(2.5)):
                if self.is_in_main():
                    return False
                if not is_scenic_camera_shutter(self.device.image):
                    continue
                observed = self._t21_read_view_index()
                if observed and 1 <= observed <= total:
                    current = observed
                    break
            if current is None:
                logger.warning('T21: camera number or shutter unavailable')
                return False
            if current == wanted:
                self._mg_settle(0.35)
                return (
                    not self.is_in_main()
                    and is_scenic_camera_shutter(self.device.image)
                    and self._t21_read_view_index() == wanted
                )
            if attempt == total:
                break
            logger.info(f'T21: view {current}/{total}, need {wanted}')
            self.device.click(SCENIC_VIEW_NEXT)
            self._mg_settle(0.8)
        logger.warning(f'T21: did not reach view {wanted}')
        return False

    def _t21_is_viewfinder_open(self) -> bool:
        img = getattr(getattr(self, 'device', None), 'image', None)
        if is_scenic_camera_shutter(img):
            return True
        return self._t21_read_view_index() is not None

    def _t21_target_framed(self) -> bool:
        """The subject in the banner varies (e.g. PL62053 is a chick). The lock ring is shared."""
        def found():
            return is_scenic_camera_shutter(self.device.image) and (
                self.appear(MG_PHOTO_FOUND) or self.appear(MG_PHOTO_LOCK)
            )

        if not found():
            return False
        self._mg_settle(0.35)
        return found()

    def _t21_close_photo_preview(self) -> None:
        """Close `pagePhotoPreview` once so `pagePhotographPlayable` can fire `ProtoPlayableEnd` if `isInTarget`."""
        if self.is_in_main() or self._t21_is_viewfinder_open():
            return
        if hasattr(self.device, 'stuck_record_add'):
            if self.appear(POPUP_CONFIRM):
                return
            if hasattr(self, 'appear_then_click') and self.appear_then_click(MENU_CLOSE):
                self._mg_settle(1.0)
                if hasattr(self.device, 'click_record_remove'):
                    self.device.click_record_remove(MENU_CLOSE)
                return
            if hasattr(self, 'handle_ui_back') and self.handle_ui_back():
                self._mg_settle(1.0)
                # These preview-close taps are deliberate recovery, not a stuck loop: don't let them
                # pile up toward GameTooManyClickError (2026-12-11: a stuck preview spammed MENU_BACK).
                if hasattr(self.device, 'click_record_remove'):
                    self.device.click_record_remove(MENU_BACK)
            return
        if hasattr(self.device, 'key_back'):
            self.device.key_back()
            self._mg_settle(1.0)
        elif hasattr(self.device, 'adb_shell'):
            self.device.adb_shell(['input', 'keyevent', '4'])
            self._mg_settle(1.0)

    def _t21_face_beam(self, spec: MinigameSpec, pos: tuple[float, float, float]) -> None:
        """
        Decelerate and turn hero forward into `world_interact:72/6/36`'s `interactHeroAngle='0#225'`
        (`±112.5°`) cone so overshooting `30127` by 0.4m never leaves the beam behind the character's back.
        """
        if not (hasattr(self.device, 'stuck_record_add') and hasattr(self, 'joystick')):
            return
        self._mg_settle(0.35)
        if (
            hasattr(self, 'minimap')
            and hasattr(self.minimap, 'update')
            and getattr(self.device, 'image', None) is not None
        ):
            self.minimap.update(self.device.image)
        here = getattr(getattr(self, 'minimap', None), 'position', None)
        if here is None:
            return
        dist = math.dist(here, pos[:2])
        if dist > 0.22:
            tx, tz = pos[0], pos[1]
            hold_s = min(max(dist * 0.32, 0.15), 0.28)
        else:
            targets = [o for o in spec.objects if o.tag == '2']
            if not targets:
                return
            t_pos = spec.object_world_pos(targets[0])
            tx, tz = t_pos[0], t_pos[1]
            hold_s = 0.14
        if math.hypot(tx - here[0], tz - here[1]) < 1e-3:
            return
        deg = math.degrees(math.atan2(tx - here[0], tz - here[1])) % 360.0
        self.device.stuck_record_clear()
        with self.joystick:
            self.joystick.hold(deg, hold_s, run=False)
        self._mg_settle(0.35)

    def _mg_face_nearby(self, pos: tuple[float, float, float]) -> None:
        """Face a nearby interactable without holding the stick through a slow cloud screenshot."""
        from tasks.map.control.joystick import walk_pulse
        from tasks.map.control.waypoint import GotoController
        from tasks.map.resource.resource import angle_diff, bearing

        if not hasattr(self.device, 'stuck_record_add') or not self.is_in_main():
            return
        self._mg_settle(0.35)
        if not self.is_in_main():
            return
        fix = self.minimap.update(self.device.image)
        if fix.position is None or fix.camera is None or fix.similarity < 0.68 or fix.inlier < 0.42:
            return
        distance = math.dist(fix.position, pos[:2])
        target = bearing(fix.position, pos)
        if distance < 0.2 or distance > 1.6:
            return
        if distance < 0.9 and fix.rotation is not None and abs(angle_diff(target, fix.rotation)) < 100:
            return
        # 10147: a 150 ms joystick.hold moved 1.13 m across the beam before the next screenshot,
        # leaving the character facing 225° while the beam was at 47°. Queue the release atomically.
        heading = target - (fix.camera + GotoController.CONE_OFFSET)
        walk_pulse(self.device, heading, min(280, max(65, round((distance - 0.6) * 650))))
        self._mg_settle(0.5)
        if self.is_in_main():
            self.minimap.update(self.device.image)

    def _t21_wait_and_trigger(
        self,
        spec: MinigameSpec,
        keywords: tuple[str, ...],
        wait_s: float = 5.2,
    ) -> Optional[str]:
        """
        Trigger `T21` (`寻觅潜影`) and keep re-tapping every `1.3s` (up to 4 taps) until `page_main` transitions
        into the challenge drawer/viewfinder, preventing single-tap slide-in swallow (`PL=10148`).
        """
        if not (hasattr(self, 'interact_row') and hasattr(self.device, 'stuck_record_add')):
            return self._mg_trigger_prompt(spec, keywords=keywords, wait_s=wait_s)
        wait = Timer(wait_s, count=4).start()
        retap = Timer(1.3)
        post_tap = Timer(2.4, count=3)
        taps = 0
        last_txt: Optional[str] = None
        for _ in self.loop(timeout=wait_s + 7.0):
            if not self.is_in_main() or self._t21_is_viewfinder_open():
                return last_txt or 'overlay'
            hit = find_safe_interact_row(self.device.image, keywords=keywords)
            if hit is not None:
                post_tap.clear()
                if taps and not retap.reached():
                    continue
                if taps >= 4:
                    break
                txt, btn = hit
                taps += 1
                last_txt = txt
                logger.info(f'Minigame T21 pl={spec.id}: clicking trigger {txt!r} (tap {taps}/4)')
                self.device.click(btn)
                if hasattr(self.device, 'click_record_remove'):
                    self.device.click_record_remove(btn)
                retap.reset()
                continue
            row = self.interact_row(SCENIC_INTERACTIONS)
            if row is not None:
                post_tap.clear()
                if taps and not retap.reached():
                    continue
                if taps >= 4:
                    break
                taps += 1
                last_txt = 'scenic_row'
                logger.info(f'Minigame T21 pl={spec.id}: clicking SCENIC_INTERACTIONS row {row} (tap {taps}/4)')
                self.device.click(row)
                if hasattr(self.device, 'click_record_remove'):
                    self.device.click_record_remove(row)
                retap.reset()
                continue
            if taps:
                post_tap.start()
                if post_tap.reached():
                    # PL20247: the prompt disappeared while the character was still
                    # sliding out of range. Re-approach if the world never went away.
                    return None
                continue
            if wait.reached():
                break
        return None

    def solve_t21_scenic_challenge(self, spec: MinigameSpec) -> str:
        """
        Type 21 (`寻影拍照`, 10 instances, `pagePhotographPlayable`):
        Approach `30127` trigger beam (`1.0m` range, `interactHeroAngle='0#225'`), align facing onto the beam,
        wait up to 5.2s for post-landing prompt, cycle `SCENIC_VIEW_NEXT` onto the valid `18064` virtual camera
        (`cameraValid == true`), sweep around `oriForward` until snapping `SCENIC_SHUTTER` + closing
        `pagePhotoPreview` dispatches `ProtoPlayableEnd` and auto-closes `pagePhotographPlayable` to `page_main`.
        """
        from tasks.explore.minigames.photo import approach_terrace, camera_order, photo_pan_steps, step_to_platform_beam

        beams = spec.objects_by_spawner(30127)
        pos = spec.object_world_pos(beams[0]) if beams else spec.pos
        here0 = getattr(getattr(self, 'minimap', None), 'position', None)
        if here0 is not None and math.dist(here0, pos[:2]) <= 6.0:
            self._mg_dismount()
        staged = None
        if (here0 is not None and 4. <= math.dist(here0, pos[:2]) <= 16.
                and not spec.forbid_fly and self.collectible_flight_enabled(spec.plane)):
            self._mg_dismount()
            staged = approach_terrace(self, spec, pos, from_stage=True)
            if staged is False:
                return FAILED
        if staged is None:
            self._mg_move_to(spec.plane, pos, threshold=.60, allow_fly=not spec.forbid_fly, speed='walk', timeout=22.)
        self._mg_dismount()
        self._mg_face_nearby(pos)
        t21_kws = (
            '开启挑战', '开始挑战', '挑战开始', '景观点', '拍照点',
            '拍照', '拍摄', '寻觅', '潜影', '挑战', '调查', '查看',
        )
        trig = self._t21_wait_and_trigger(spec, keywords=t21_kws, wait_s=5.2)
        corrected = False
        # PL10148: the apparent beam moved 376px across a 44° turn,
        # matching the chain mechanism 13m south, beside two wild Kibo.
        for _ in range(0 if spec.id == 10148 and game_lang() == 'cn' else 7):
            if trig is not None or not step_to_platform_beam(self, spec, pos, continuing=corrected):
                break
            corrected = True
            trig = self._t21_wait_and_trigger(spec, keywords=t21_kws, wait_s=2.1)
        if trig is None and not corrected:
            self._mg_move_to(spec.plane, pos, threshold=0.50, allow_fly=False, speed='walk', timeout=7.0)
            self._mg_face_nearby(pos)
            trig = self._t21_wait_and_trigger(spec, keywords=t21_kws, wait_s=3.8)
        if (trig is None and not corrected and staged is None
                and self._mg_climb_upper_platform_if_needed(spec, pos, threshold=1.0)):
            self._mg_face_nearby(pos)
            trig = self._t21_wait_and_trigger(spec, keywords=t21_kws, wait_s=5.0)
        if trig is None:
            return FAILED
        self._mg_dismiss_intro(start_drawer=True)
        opened = False
        for _ in self.loop(timeout=9.0):
            if self._t21_is_viewfinder_open():
                opened = True
                break
            self._mg_dismiss_intro(start_drawer=True)
        if not opened:
            self._mg_safe_exit()
            return FAILED

        cams = [o for o in spec.objects if o.tag == '1' or o.spawner in (18060, 18064)]
        total_cams = max(len(cams), 1)
        valid_indices = t21_valid_camera_indices(spec)
        # Hard wall-clock bound: if the composition never locks, bail cleanly instead of spinning the
        # pan/shutter/close cycle until the scheduler kills the task (2026-12-11 T21 click-spam incident).
        t21_budget = Timer(150.0).start()
        for want_idx in camera_order(spec, valid_indices, total_cams):
            if t21_budget.reached():
                break
            if not self._t21_select_view(want_idx, total_cams):
                if want_idx not in valid_indices and self._t21_is_viewfinder_open():
                    continue
                break

            supplemental = want_idx not in valid_indices
            steps = photo_pan_steps(spec, self.device.image, latest=lambda: self.device.image,
                                    supplemental=supplemental)
            for dx, dy in steps:
                if t21_budget.reached():
                    break
                if dx or dy:
                    if not hasattr(self.device, 'drag'):
                        continue
                    self.device.drag((640, 360), (640 + dx, 360 + dy), name='T21_CAMERA_PAN')
                    if hasattr(self.device, 'click_record_remove'):
                        self.device.click_record_remove('T21_CAMERA_PAN')
                    self._mg_settle(0.9 if supplemental else 0.5)
                if not self._t21_is_viewfinder_open():
                    return FAILED
                if self._t21_target_framed():
                    self.device.click(SCENIC_SHUTTER)
                    if hasattr(self.device, 'click_record_remove'):
                        self.device.click_record_remove(SCENIC_SHUTTER)
                    self._mg_settle(1.4)
                    if self.is_in_main():
                        return DONE
                    self._t21_close_photo_preview()
                    if self.is_in_main():
                        return DONE
                    if not self._t21_is_viewfinder_open():
                        return FAILED

        self._mg_safe_exit()
        return FAILED

    def solve_t23_defense_wave(self, spec: MinigameSpec) -> str:
        from tasks.explore.minigames.scarecrow import defend_scarecrow

        return defend_scarecrow(self, spec)

    def _t31_is_active(self) -> bool:
        """The white heading fades over the START banner. The cyan restart link stays visible."""
        return (self.appear(MG_SUBMAP_RESTART, similarity=0.78)
                or self.appear(MG_SUBMAP_CHALLENGE_CHECK, similarity=0.75))

    def _t31_wait_shuffle_end(self, spec: MinigameSpec, shuffle_s: float = 16.8) -> bool:
        """Follow the jumping crate and the moving pairs until the camera returns to the player."""
        from tasks.explore.minigames.wumi_shuffle import WumiShuffle

        tracker = WumiShuffle()
        self._t31_slot = None
        seen_active = False
        last_fix = time.monotonic()
        shuffle = Timer(shuffle_s).start()
        for _ in self.loop(timeout=shuffle_s + 4):
            active = self._t31_is_active()
            if active:
                seen_active = True
                now = time.monotonic()
                image = getattr(getattr(self, 'device', None), 'image', None)
                tracker.observe(image, now)
                # The character stands still during the cutaway. Keep a local fix, otherwise
                # the 16 s gap forces a full-plane search right before the short precision walk.
                if image is not None and now - last_fix >= 3.0:
                    self.minimap.update(image, rotation=False)
                    last_fix = now
            elif seen_active:
                logger.warning(f'T31 pl={spec.id}: lost challenge HUD before shuffle ended')
                return False
            if shuffle.reached():
                self._t31_slot = tracker.slot()
                logger.info(f'T31 pl={spec.id}: zero-based jump={tracker.jump}, '
                            f'swaps={tracker.swaps}, selected={self._t31_slot}')
                return active
        return False

    def _t31_select(self, crates, pos, stand=None):
        """Keep the same slot and row through two fresh frames before tapping."""
        from tasks.explore.minigames.wumi_shuffle import (
            crate_camera_turn, crate_prompt, facing_crate, isolated_highlight,
        )
        from tasks.map.control.joystick import walk_pulse
        from tasks.map.control.waypoint import GotoController, MotionModel
        from tasks.map.resource.resource import angle_diff, bearing

        last = last_camera = previous = None
        faced = False
        pulses = turns = 0
        previous_turn = None
        for _ in self.loop(skip_first=False, timeout=14.0):
            if (not self.is_in_main() or not self._t31_is_active()
                    or self.appear(POPUP_CONFIRM) or self.is_field_combat()):
                return False
            fix = self.minimap.update(self.device.image)
            here = fix.position
            if here is None or not fix.local or fix.similarity < 0.68 or fix.inlier < 0.42:
                last = last_camera = previous = None
                continue
            stable = last is not None and math.dist(last, here) < .25
            steady = (last_camera is not None and fix.camera is not None
                      and abs(angle_diff(last_camera, fix.camera)) < 9.)
            last, last_camera = here, fix.camera
            distance = math.dist(here, pos[:2])
            nearest_other = min(math.dist(here, c[:2]) for c in crates if c != pos)
            at_slot = distance <= 1.25 and distance + .12 < nearest_other
            if distance > 2.25 or (not at_slot and previous is not None):
                logger.info(f'T31: drifted away from {pos[:2]} to {here}')
                return False
            aligned = at_slot and facing_crate(here, fix.rotation, crates, pos)
            highlighted = at_slot and not aligned and isolated_highlight(self.device.image, fix, crates, pos)
            row = crate_prompt(self.device.image) if aligned or highlighted else None
            if row:
                evidence = 'outline' if highlighted else 'facing'
                if (stable and steady and previous and previous[0] == evidence
                        and math.dist(row.center, previous[1]) <= 6.):
                    logger.info(f'T31: selecting {pos[:2]} at {here}, row={row.ocr_text}, verified by {evidence}')
                    self.device.click(row.button)
                    return True
                previous = evidence, row.center
                continue
            previous = None
            if not stable or not steady or pulses >= 3:
                continue
            # PL20242: the final walk coasted 0.8 m after "arrive". Correct
            # sideways from a stationary fix before trying to turn towards the box.
            offset = math.dist(here, stand[:2]) if stand else 0.
            if stand and (not at_slot or offset > .60):
                heading = bearing(here, stand)
                duration = max(110, min(420, round(1000 * (offset - .25) / MotionModel.WALK_SPEED)))
                faced = False
            elif at_slot and .25 <= distance:
                turn = crate_camera_turn(fix.camera, here, pos, previous_turn)
                if turn is not None and turns < 2:
                    logger.info(f'T31: centre crate from {fix.camera:.0f} towards {bearing(here, pos):.0f}, '
                                f'turn {turn:.1f}')
                    self.joystick.camera_turn(turn)
                    self._mg_settle(.7)
                    turns += 1
                    previous_turn = fix.camera, turn
                    last = last_camera = None
                    faced = False
                    continue
                if faced:
                    continue
                heading = bearing(here, pos)
                duration = 95
                faced = True
            else:
                continue
            logger.info(f'T31: correct from {here} towards {heading:.0f} for {duration}ms')
            walk_pulse(self.device, heading - fix.camera - GotoController.CONE_OFFSET, duration)
            self._mg_settle(.55)
            pulses += 1
            last = last_camera = None
        return False

    def _t31_pick_result(self):
        from assets.base.popup.asset import GET_REWARD
        from tasks.explore.minigames.wumi_shuffle import OCR_WUMI_COUNT

        returned = 0
        zeros = 0
        ones = 0
        self._t31_missed = False
        for _ in self.loop(skip_first=False, timeout=11):
            if self.appear(GET_REWARD):
                return 'reward'
            active = self._t31_is_active()
            if not active:
                ones = 0
            if active:
                returned = 0
                count = parse_progress_pair(OCR_WUMI_COUNT.ocr_single_line(self.device.image))
                ones = ones + 1 if count == (1, 1) else 0
                if ones >= 2:
                    self._mg_wumi_found = True
                    return 'reward'
                zeros = zeros + 1 if count == (0, 1) else 0
            elif self.is_in_main():
                # On a wrong pick, 0/1 stays up for ~7 s. Only retry if the original
                # challenge has actually returned. Never use the abandon dialog.
                if zeros >= 2:
                    self._t31_missed = True
                zeros = 0
                hit = find_safe_interact_row(self.device.image, keywords=('深藏器中',))
                returned = returned + 1 if hit and _is_t31_row(hit[0]) else 0
                if returned >= 2:
                    return 'restart'
            else:
                returned = zeros = 0
        return 'active' if zeros >= 2 else 'unknown'

    def _t31_reacquire_start(self, spec):
        """The world trigger can be outside interaction range at the end of the crate row."""
        if not self.is_in_main() or self.is_field_combat() or self._t31_is_active():
            return False
        if not self._mg_move_to(spec.plane, spec.pos, threshold=0.8, allow_fly=False, speed='walk', timeout=9.0):
            return False
        previous = None
        for _ in self.loop(skip_first=False, timeout=4.0):
            if not self.is_in_main() or self.appear(POPUP_CONFIRM) or self._t31_is_active():
                return False
            hit = find_safe_interact_row(self.device.image, keywords=('深藏器中',))
            label = hit[0].replace('·', '') if hit else ''
            if _is_t31_row(label) and label == previous:
                return True
            previous = label
        return False

    def _t31_try_crate(self, spec: MinigameSpec, pos: tuple[float, float, float]) -> bool:
        """A missing row, a dialog and an unchanged 0/1 cannot establish completion."""
        from tasks.explore.minigames.wumi_shuffle import crate_approach, ordered_crates

        crates = ordered_crates(spec)
        point = crate_approach(spec, crates, crates.index(pos))
        # Stop the continuous walk before the last metre. A walk timeout close
        # to the solid box still permits an independently verified short step.
        for threshold in (1.05, .80, .65):
            self._mg_move_to(spec.plane, point, threshold=threshold, allow_fly=False,
                             speed='walk', timeout=12.0)
            if not self._t31_select(crates, pos, point):
                if (not self.is_in_main() or not self._t31_is_active()
                        or self.appear(POPUP_CONFIRM) or self.is_field_combat()):
                    return False
                continue
            result = self._t31_pick_result()
            logger.info(f'T31 pl={spec.id}: pick result={result}')
            if result == 'reward':
                return True
            if result != 'active':
                self._t31_retry_available = result == 'restart'
                if result == 'unknown' and getattr(self, '_t31_missed', False):
                    self._t31_retry_available = self._t31_reacquire_start(spec)
                return False
            # The pick was swallowed (PL20242: an intact crate and 0/1 after 16 s).
            # Require two fresh prompt frames at this same crate before another tap.
        return False

    def solve_t31_hidden_wumi_photo(self, spec: MinigameSpec) -> str:
        """Track each shuffle independently. Repeat once only after the world trigger returns."""
        from tasks.explore.minigames.wumi_shuffle import ordered_crates, sign_approach

        self._mg_dismount()
        crates = ordered_crates(spec)
        if not crates:
            return FAILED
        for _ in range(2):
            # The floating 乌咪 name can precede the actual row in OCR (pl=20243).
            trig = self._mg_trigger_prompt(spec, keywords=('深藏器中',), wait_s=3.0)
            if (trig is None and self.is_in_main() and not self._t31_is_active()
                    and not self.is_field_combat() and not self.appear(POPUP_CONFIRM)):
                side = sign_approach(spec)
                self._mg_move_to(spec.plane, side or spec.pos, threshold=.45 if side else .65,
                                 speed='walk', allow_fly=False, timeout=8.)
                if (self.is_in_main() and not self._t31_is_active()
                        and not self.is_field_combat() and not self.appear(POPUP_CONFIRM)):
                    trig = self._mg_trigger_prompt(spec, keywords=('深藏器中',), wait_s=2.8)
                if (trig is None and self.is_in_main() and not self._t31_is_active()
                        and not self.is_field_combat() and not self.appear(POPUP_CONFIRM)):
                    self._mg_face_nearby(spec.pos)
                    trig = self._mg_trigger_prompt(spec, keywords=('深藏器中',), wait_s=2.)
            if not trig or trig == 'overlay':
                return FAILED
            if not self.is_in_main() and not self._t31_is_active():
                self._mg_dismiss_intro(start_drawer=True)
            # The swaps are told from looks about .3 s apart, faster ones were never tried on this row
            self.device.screenshot_interval_set(.3)
            try:
                if not self._t31_wait_shuffle_end(spec) or self._t31_slot is None:
                    logger.warning(f'T31 pl={spec.id}: missing or incomplete shuffle')
                    return FAILED
            finally:
                self.device.screenshot_interval_set()
            self._t31_retry_available = False
            if self._t31_try_crate(spec, crates[self._t31_slot]):
                self._mg_settle(1.0)
                if not self.is_in_main():
                    self.close_overlay_to_main(timeout=6.0, settle=0.5)
                return DONE
            if not self._t31_retry_available:
                break
        return FAILED

    def solve_t09_spirit_steps(self, spec: MinigameSpec) -> str:
        """祭火之坛. Each 调查 toggles several fires, so a missed or repeated tap invalidates the plan."""
        from tasks.explore.minigames.altar import fire_child_plan
        from tasks.explore.minigames.altar_fire import approach_altar_fire
        from tasks.explore.minigames.fire_approach import approach_first_fire
        from tasks.explore.minigames.fire_opening import fire_hud
        from tasks.map.route.navmesh import WATER_TAG

        child = spec.type == 39
        toggles = fire_child_plan(spec) if child else solve_t09_pillar_toggles(spec)
        chests = spec.objects_by_spawner(50030)
        fires = [spec.object_world_pos(o) for o in spec.objects_by_spawner(6021521, 6021522, 6021523)]
        if not toggles or len(chests) != (0 if child else 1) or len(fires) < 2:
            return SKIP
        walk = self.nav_walk(spec.plane) if not child and self._has_nav_context() else None

        def active():
            if child:
                # 19:24 (mg-altar8) PL10174: over the bright stairs the header template failed for seconds; the altar's
                # own check also matches the header's white glyph and tolerates a few hidden frames.
                from tasks.explore.minigames.altar import _active as altar_active

                for _ in self.loop(skip_first=False, timeout=Timer(3., count=4)):
                    if altar_active(self):
                        return True
                return False
            return (self.appear(MG_SUBMAP_CHALLENGE_CHECK, similarity=0.78)
                    or self.appear(MG_SUBMAP_RESTART, similarity=0.78)
                    or (spec.id == 10270 and fire_hud(self, spec)))

        def location():
            fix = self.minimap.update(self.device.image, rotation=False)
            if (getattr(fix, 'plane', spec.plane) != spec.plane or not getattr(fix, 'local', True)
                    or fix.similarity < .68 or fix.inlier < .42):
                return None
            return fix.position

        def passes_fire(a, b, goal):
            # PL20237: the leg from fire 1 to 3 goes through the solid
            # centre of fire 2. Do not count the bowl we are leaving.
            dx, dz = b[0] - a[0], b[1] - a[1]
            length = math.hypot(dx, dz)
            for other in fires:
                if other == goal or math.dist(a[:2], other[:2]) <= 1.4:
                    continue
                rx, rz = other[0] - a[0], other[1] - a[1]
                if (0 < rx * dx + rz * dz < length * length and abs(rx * dz - rz * dx) < 1.25 * length):
                    return True
            return False

        def clear_leg(a, b, goal, leaving):
            if passes_fire(a, b, goal) or not self.nav_flight_clear_of_gates(spec.plane, a[:2], b[:2]):
                return False
            line = walk.line(a[:2], b[:2])
            if line.is_blocked or line.water or line.steep:
                return False
            mesh = walk.mesh
            steps = max(1, math.ceil(line.length / .45))
            for k in range(1, steps + 1):
                pt = tuple(x + (y - x) * k / steps for x, y in zip(a[:2], b[:2]))
                tiles = [t for t in mesh.candidates(pt) if mesh.contains(t, pt)]
                if not tiles:
                    # Fire 0 of PL20237 lies in the wall margin. Only the
                    # known solid endpoints may be off mesh, never the flank.
                    if ((leaving and k < steps and line.length * k / steps < .85)
                            or (not leaving and line.length * (steps - k) / steps < .85)):
                        continue
                    return False
                if any(mesh.tags[t] == WATER_TAG or abs(mesh.height(t, pt) - goal[2]) > 1.25 for t in tiles):
                    return False
            return True

        def side_point(here, pos):
            angle = math.atan2(pos[1] - here[1], pos[0] - here[0])
            # The southeast flank of PL20237 is 8.45 m lower. Both the
            # outbound and return leg must remain on the altar floor.
            mesh = getattr(walk, 'mesh', None)
            survey = mesh is not None and mesh.tags is not None and mesh.vertex_y is not None
            for fraction, width, offset in ((.5, 2.2, 0), (.5, 2.8, 0), (.1, 4., 0),
                                            (.5, 2.2, math.pi / 4), (.5, 2.2, -math.pi / 4)):
                sides = [(here[0] + (pos[0] - here[0]) * fraction - d * math.sin(angle + offset),
                          here[1] + (pos[1] - here[1]) * fraction + d * math.cos(angle + offset), pos[2])
                         for d in (-width, width)]
                for flank in sorted(sides, key=lambda p: min(math.dist(p[:2], f[:2]) for f in fires if f != pos),
                                    reverse=True):
                    if walk is None:
                        return flank
                    if (survey and all(math.dist(flank[:2], f[:2]) > 1.75 for f in fires)
                            and clear_leg(here, flank, pos, True) and clear_leg(flank, pos, pos, False)):
                        return flank
            return None

        def investigate(pos, started, *, verify_third=False):
            # PL20236 and PL20379 opened at 2.1 / 1.6 m despite a timeout at the solid centre.
            # PL20237 stopped at an intervening fire: the same 调查 row would toggle the wrong one.
            previous = previous_centre = None
            for _ in self.loop(skip_first=False, timeout=4.2):
                if not self.is_in_main():
                    return False
                if walk is not None and (self.appear(POPUP_CONFIRM) or self.is_field_combat()):
                    return False
                if started and not active():
                    previous = None
                    continue
                if spec.id == 10270 and walk is not None and not started and game_lang() == 'cn' and active():
                    return False
                if verify_third:
                    from tasks.explore.minigames.fire_third import safe_third_read

                    if not safe_third_read(self):
                        return False
                here = location()
                dist = math.dist(here, pos[:2]) if here is not None else math.inf
                if dist > 2.2 or any(math.dist(here, p[:2]) < dist + 0.25 for p in fires if p != pos):
                    previous = None
                    continue
                rows = [r for r in OCR_MG_INTERACT.detect_and_ocr(self.device.image)
                        if (r.ocr_text or '').replace(' ', '') in ('调查', '調べる')]
                centre = getattr(rows[0], 'center', None) if len(rows) == 1 else None
                stable = centre is None or previous_centre is not None and math.dist(previous_centre, centre) <= 8
                if (len(rows) == 1 and previous is not None and math.dist(previous, here) <= 0.45
                        and stable):
                    logger.info(f'T09 pl={spec.id}: investigating {pos[:2]} from {here}')
                    self.device.click(rows[0].button)
                    return True
                previous = here if len(rows) == 1 else None
                previous_centre = centre
            return False

        self._mg_dismount()
        fresh_20237 = False
        for i, node in enumerate(toggles):
            pos = spec.object_world_pos(node)
            here = location() if self.is_in_main() else None
            short = None
            if here is None or (child and not active()):
                return FAILED
            if walk is not None and i and 2.2 < math.dist(here, pos[:2]) <= 7.5 and passes_fire(here, pos, pos):
                if not active() or self.appear(POPUP_CONFIRM) or self.is_field_combat():
                    return FAILED
                flank = side_point(here, pos)
                if flank is None:
                    return FAILED
                logger.info(f'T09 pl={spec.id}: avoid intervening fire via {flank[:2]} before fire {node.idx}')
                if not self._mg_move_to(spec.plane, flank, threshold=.65, allow_fly=False, speed='walk', timeout=8.):
                    if not fresh_20237 or i != 2:
                        return FAILED
                    from tasks.explore.minigames.fire_third import reach_third

                    if not reach_third(self, spec, walk, here, flank, node):
                        return FAILED
                    short = True
                if not self.is_in_main() or self.appear(POPUP_CONFIRM) or self.is_field_combat() or not active():
                    return FAILED
                here = location()
                if here is None or (not short and (math.dist(here, flank[:2]) > 1.
                                                   or not clear_leg(here, pos, pos, False))):
                    return FAILED
            # PL20239 spans 32 m; walking the full leg at 1.3 m/s can expire before
            # the last fire. Slow down for the close approach.
            speed = 'run' if math.dist(here, pos[:2]) > 9 else 'walk'
            if child:
                short = approach_altar_fire(self, spec, node, here)
            elif not i:
                short = approach_first_fire(self, spec, here, pos, walk)
            if short is False:
                return FAILED
            if short is None:
                self._mg_move_to(spec.plane, pos, threshold=1.3, allow_fly=False, speed=speed, timeout=18.)
            if not i and spec.id == 20237 and walk is not None and game_lang() == 'cn':
                fresh_20237 = not active()
            investigated = investigate(pos, child or i > 0,
                                       verify_third=bool(fresh_20237 and i == 2 and short is True))
            if not investigated and fresh_20237 and i == 2 and not short and node.idx == 3:
                from tasks.explore.minigames.fire_third import face_third

                turned = face_third(self, spec, walk, node)
                if turned is not None:
                    if not turned or not investigate(pos, True, verify_third=True):
                        return FAILED
                    investigated = True
            if not investigated and spec.id == 20239 and node.idx == 1 and not child and i > 0:
                from tasks.explore.minigames.fire_facing import face_second_fire

                facing = face_second_fire(self, spec, node)
                if facing in (FAILED, SKIP):
                    return facing
                if facing == 'turned':
                    if not investigate(pos, True):
                        return FAILED
                    investigated = True
            if not investigated:
                if short:
                    return FAILED
                # Landing on the first bowl can leave the character facing away. Approach from a
                # different side, also walking around any intervening bowl in a row of fires.
                here = location() if self.is_in_main() else None
                if here is None or math.dist(here, pos[:2]) > 7.5:
                    return FAILED
                if walk is not None and (self.appear(POPUP_CONFIRM) or self.is_field_combat() or (i and not active())):
                    return FAILED
                flank = side_point(here, pos)
                if not flank or not self._mg_move_to(spec.plane, flank, threshold=.7, allow_fly=False,
                                                     speed='walk', timeout=7.):
                    return FAILED
                if walk is not None:
                    here = location() if self.is_in_main() else None
                    if (here is None or math.dist(here, flank[:2]) > 1. or self.appear(POPUP_CONFIRM)
                            or self.is_field_combat() or (i and not active()) or not clear_leg(here, pos, pos, False)):
                        return FAILED
                self._mg_move_to(spec.plane, pos, threshold=1.1, allow_fly=False, speed='walk', timeout=8.)
                if not investigate(pos, child or i > 0):
                    logger.warning(f'T09 pl={spec.id}: no confirmed 调查 at fire {node.idx}')
                    return FAILED
            if child and spec.id == 10174:
                from tasks.explore.minigames.altar_fire import released

                # The row returns on the lit bowl. Only its brief absence shows the tap was taken.
                if not released(self):
                    logger.warning(f'T09 pl={spec.id}: 调查 never left fire {node.idx}')
                    return FAILED
            self._mg_settle(0.9)
            if not self.is_in_main():
                self._mg_dismiss_intro(start_drawer=False)
            # Expect the objective after starting, then its disappearance after the last toggle.
            expected = child or i + 1 < len(toggles)
            matches = 0
            for _ in self.loop(skip_first=False, timeout=5.):
                matches = matches + 1 if self.is_in_main() and active() == expected else 0
                if matches >= 2:
                    break
            else:
                logger.warning(f'T09 pl={spec.id}: unexpected challenge HUD after fire {node.idx}')
                return FAILED

        if child:
            # T14 retains its own HUD and checks the repair counter at the pillar. The
            # sub-puzzle has no chest and cannot authorize a sweep of nearby field chests.
            return DONE
        chest = spec.object_world_pos(chests[0])
        # A nearby field chest may already have a row before the final fire (PL20379). Only
        # collect at the reward coordinates, with no aerial detour or general chest sweep.
        self._mg_move_to(spec.plane, chest, threshold=1.3, allow_fly=False, speed='walk', timeout=24.)
        for _ in self.loop(skip_first=False, timeout=4.):
            if not self.is_in_main() or active():
                return FAILED
            here = location()
            if here is None or math.dist(here, chest[:2]) > 1.7:
                continue
            if self.interact_until_gone(CHEST_INTERACTIONS, wait=4., settle=0.6):
                self.chest_count += 1
                return DONE
            break
        return FAILED

    def solve_t01_wind_chest(self, spec: MinigameSpec) -> str:
        """
        Type 1 (`顺序星石神圣宝箱` / `风元素机关宝箱`, 1 instance `pl=62099`):
        Activate `btn_tar` (`40010`) and touch each investigation stone in `str_stone_sequence`
        (`stone1 -> stone2 -> stone3 -> stone4`, `40101`), or cast Anemo (`风`) on `6021050` if present,
        then claim the `50040 神圣宝箱`.
        """
        self._mg_dismount()
        seq_tags = [t.strip() for t in spec.parsed_params().get('str_stone_sequence', '').split(',') if t.strip()]
        if seq_tags:
            starters = spec.objects_by_tag('btn_tar') or spec.objects_by_spawner(40010)
            if starters:
                s_pos = spec.object_world_pos(starters[0])
                self._mg_move_to(spec.plane, s_pos, threshold=1.0, allow_fly=not spec.forbid_fly, timeout=20.0)
                self._mg_dismount()
                self._mg_trigger_prompt(
                    spec,
                    keywords=('开启', '启动', '挑战', '调查', '触碰', '激活', '互动', '开始'),
                    wait_s=4.2,
                )
                self._mg_settle(1.0)
                if not self.is_in_main():
                    self._mg_dismiss_intro(start_drawer=True)
            for tag in seq_tags:
                nodes = spec.objects_by_tag(tag)
                if not nodes:
                    continue
                npos = spec.object_world_pos(nodes[0])
                self._mg_move_to(spec.plane, npos, threshold=1.0, allow_fly=not spec.forbid_fly, timeout=28.0)
                self._mg_dismount()
                self._mg_trigger_prompt(
                    spec,
                    keywords=('调查', '触碰', '点亮', '激活', '开启', '启动', '互动', '查看'),
                    wait_s=4.0,
                )
                self._mg_settle(0.8)
            self._mg_settle(1.2)
            return self._mg_claim_all_rewards(spec, require_chest=True)

        altars = spec.objects_by_spawner(6021050)
        if altars:
            self._mg_move_to(spec.plane, spec.object_world_pos(altars[0]), threshold=2.0, allow_fly=False, timeout=12.0)
        self._try_puzzle_grid_slots(f'T01 pl={spec.id}', element='风', single_shot=False)
        self._mg_settle(1.5)
        return self._mg_claim_all_rewards(spec, require_chest=True)

    def solve_t13_monument_square(self, spec: MinigameSpec) -> str:
        """
        Type 13 (`遗碑方阵`, 9 instances, `guide_pic 7301/7302`):
        Reconstruct the exact 3D chessboard, compute the shortest BFS sequence of `za` pillar toggles
        and directional floating-tablet pushes, execute every step on foot, and open the `50030 金质宝箱`.
        """
        plan = solve_t13_monument_square(spec)
        if not plan:
            logger.info(f'T13 pl={spec.id}: empty or unsupported chessboard, SKIP')
            return SKIP
        from tasks.explore.minigames.monument import MonumentSquare

        return MonumentSquare(self, spec).run(plan)

    def solve_t38_guiding_bird(self, spec: MinigameSpec) -> str:
        """
        Type 38 (`洄洇鸟`, 9 instances, `guide_pic 16501/16502`):
        Approach `navigator` (`800022`), then physically walk right through the center of `target`
        (`800021` `元素漩涡`, collected on body contact per `guide_pic 16502: 触碰元素漩涡`).
        """
        navs = spec.objects_by_tag('navigator') or spec.objects_by_spawner(800022)
        targs = spec.objects_by_tag('target') or spec.objects_by_spawner(800021)
        dest = spec.object_world_pos(targs[0]) if targs else spec.pos
        if navs:
            n_pos = spec.object_world_pos(navs[0])
            self._mg_move_to(
                spec.plane, n_pos, threshold=1.0, allow_fly=not spec.forbid_fly, timeout=18.0
            )
            self._mg_dismount()
            self._mg_trigger_prompt(spec, keywords=('触碰', '跟随', '洄洇鸟', '调查', '互动'), wait_s=1.0)
            self._mg_settle(0.8)
        else:
            self._mg_dismount()
        here = getattr(getattr(self, 'minimap', None), 'position', None)
        self._mg_move_to(spec.plane, dest, threshold=0.55, allow_fly=False, speed='walk', timeout=16.0)
        # Walk 1.1m past the vortex center along our approach line so body collision always registers.
        if here is not None:
            dx = float(dest[0]) - float(here[0])
            dz = float(dest[1]) - float(here[1])
            norm = math.hypot(dx, dz)
            ux, uz = (dx / norm, dz / norm) if norm > 0.2 else (1.0, 0.0)
        else:
            ux, uz = (1.0, 0.0)
        through_pos = (float(dest[0]) + 1.1 * ux, float(dest[1]) + 1.1 * uz, float(dest[2]))
        self._mg_move_to(spec.plane, through_pos, threshold=0.65, allow_fly=False, speed='walk', timeout=8.0)
        self._mg_trigger_prompt(spec, keywords=('触碰', '元素漩涡', '漩涡', '调查', '开启', '互动'), wait_s=1.0)
        self._mg_settle(1.6)
        return self._mg_claim_all_rewards(spec, require_chest=False)

    def solve_t28_chick_escort(self, spec: MinigameSpec) -> str:
        """T28 苗鸡护送. Rescue at the cage before walking to the ambush and safe zone."""
        from tasks.explore.minigames.escort import chick_escort, on_foot

        with on_foot(self):
            return chick_escort(self, spec)

    # ------------------------------------------------------------------
    # Tier 1: Deterministic 3-Star Minigame Solvers (auto-retry until 3★)
    # ------------------------------------------------------------------

    def solve_t19_armadillo_bowling(self, spec: MinigameSpec) -> str:
        """T19 滚地飞犰."""
        from tasks.explore.minigames.bowling import play_bowling

        return play_bowling(self, spec)

    def solve_t26_dulu_herding(self, spec: MinigameSpec) -> str:
        """T26 嘟噜回巢. Start the timed challenge and drive the actual qibo into the pen."""
        from tasks.explore.minigames.escort import dulu_herding, on_foot

        with on_foot(self):
            return dulu_herding(self, spec)

    def solve_t02_mount_race(self, spec: MinigameSpec) -> str:
        """T02 坐骑挑战. Follow the ordered speed seeds on the mount within the course time limit."""
        from tasks.explore.minigames.race import mount_race
        from tasks.explore.minigames.race_approach import approach_race_sign

        if not approach_race_sign(self, spec):
            return FAILED
        return mount_race(self, spec)

    def solve_t05_chick_seeds(self, spec: MinigameSpec) -> str:
        """T05 变身菜鸡. Collect the tagged seeds and verify the actual tier before claiming rewards."""
        from tasks.explore.minigames.chick import chick_seeds

        return chick_seeds(self, spec)

    def mg_stats(self) -> MinigameStats:
        stats = getattr(self, '_mg_stats', None)
        if stats is None:
            name = getattr(getattr(self, 'config', None), 'config_name', None)
            stats = self._mg_stats = MinigameStats.for_config(name) if name else MinigameStats()
        return stats

    def _mg_stats_record(self, spec: MinigameSpec, res: str) -> None:
        if res not in (DONE, FAILED) or not hasattr(getattr(self, 'config', None), 'config_name'):
            return
        try:
            stats = self.mg_stats()
            stats.record(spec.type, res == DONE, time.time())
            stats.save()
        except Exception as e:
            logger.warning(f'Minigame stats not kept: {e}')


    def on_route_stop_done(self, stop, record=None):
        """A challenge won below 3 stars keeps them in the record: the 3 star phase picks it again."""
        stars = getattr(self, '_mg_stars', None)
        if record is not None and stars is not None and stop.target.key in record.entries:
            record.entries[stop.target.key]['stars'] = int(stars)
        self._mg_stars = None
        super().on_route_stop_done(stop, record=record)

    def solver_for_type(self, ptype: int) -> Optional[Callable[[MinigameSpec], str]]:
        return {
            1: self.solve_t01_wind_chest,
            2: self.solve_t02_mount_race,
            3: self.solve_t03_enemy_camp,
            4: self.solve_t04_thunder_gate,
            5: self.solve_t05_chick_seeds,
            6: self.solve_t06_wind_chime,
            7: self.solve_t16_zuzanka_stack,
            8: self.solve_t08_one_stroke_tiles,
            9: self.solve_t09_spirit_steps,
            11: self.solve_t11_pointing_grass,
            12: self.solve_t12_guarded_chest,
            13: self.solve_t13_monument_square,
            14: self.solve_t14_altar,
            16: self.solve_t16_zuzanka_stack,
            17: self.solve_t17_sacred_chest,
            18: self.solve_t18_flower_music,
            19: self.solve_t19_armadillo_bowling,
            21: self.solve_t21_scenic_challenge,
            23: self.solve_t23_defense_wave,
            24: self.solve_t24_pot_whack_wumi,
            26: self.solve_t26_dulu_herding,
            28: self.solve_t28_chick_escort,
            29: self.solve_t29_guarded_cage,
            31: self.solve_t31_hidden_wumi_photo,
            35: self.solve_t35_kibo_link,
            38: self.solve_t38_guiding_bird,
            41: self.solve_t41_count_cloud,
        }.get(int(ptype))

    # World enemy groups of the challenge played now, () where nobody looked for a special kibo beside them
    _mg_groups = ()

    def _mg_play(self, spec, solver) -> str:
        """
        Run the solver. Before a challenge that strikes: the marker of a special kibo near is reacted to as the player
        set it, and under strict field_must_leave() looks for one from the mount. That look counts for the wild kibo
        beside the challenge; its own enemies go by their group from then on, as no mount comes out during a round.
        """
        if not minigame_attacks(spec):
            return solver(spec)
        special = self.field_special_kibo()
        if special is not None and not (special[0] == 'marker' and self.field_special_marker()):
            logger.info(f'WorldMinigames: special kibo {special} by pl={spec.id}, not played')
            return SKIP
        if self.field_must_leave():
            self.field_unproven_log(f'小游戏 {spec.id}', f'Minigame {spec.id}')
            return SKIP
        self._mg_groups = tuple(o.expand_id for o in spec.objects_by_spawner(99010, 99012, 99016))
        try:
            return solver(spec)
        finally:
            self._mg_groups = ()

    def field_must_leave(self, groups=(), boss=None):
        return super().field_must_leave(groups or (() if boss is not None else self._mg_groups), boss)

    def collect_minigame(self, stop) -> str:
        """Dispatch a `RouteStop(kind='minigame')` to its type-specific solver."""
        wind_review = vars(self).pop('_wind_node_review', None)
        self._mg_tried = None
        self._mg_unfinished_stronghold = None
        if hasattr(self, 'is_stop_blocked_by_energy_door') and self.is_stop_blocked_by_energy_door(stop):
            logger.warning(f'WorldMinigames: {stop} is inside a still-locked energy door, returning FAILED')
            return FAILED
        tgt = getattr(stop, 'target', None)
        if tgt is not None and getattr(tgt, 'plane', 0):
            sig = (int(tgt.plane), int(getattr(tgt, 'region', 0) or 0))
            if getattr(self, '_last_mg_scan_sig', None) != sig:
                self._last_mg_scan_sig = sig
                try:
                    from tasks.explore.region_plan import update_live_scanning_region

                    update_live_scanning_region(
                        getattr(self, 'config', None),
                        getattr(self, '_active_route_record', None),
                        plane=sig[0],
                        region_id=sig[1],
                        category='minigame',
                    )
                except Exception:
                    pass
        pid = stop.target.ref if stop.target is not None else 0
        spec = minigame_spec(pid)
        if spec is None:
            logger.warning(f'WorldMinigames: unknown playable_id={pid} at {stop}')
            return SKIP
        if getattr(self, 'mg_rest_enabled', True) and self.mg_stats().resting(spec.type, time.time()):
            logger.info(f'WorldMinigames: type T{spec.type:02d} rests until the next server day, SKIP')
            return SKIP
        solver = self.solver_for_type(spec.type)
        if solver is None:
            logger.info(f'WorldMinigames: type T{spec.type:02d} (pl={spec.id}) solver not yet registered, SKIP')
            return SKIP
        logger.hr(f'Minigame T{spec.type:02d} pl={spec.id} (3★={spec.target_3star_score})', level=2)
        before_chests = self.chest_count
        self._mg_active_race = None
        self._mg_checked_totem = None
        self._mg_checked_grass = None
        self._mg_checked_camp = None
        self._mg_checked_escort = None
        self._mg_checked_wind = None
        self._mg_wumi_found = False
        res = FAILED
        # A solver that knows the stars of a won round sets them (on_route_stop_done records them)
        self._mg_stars = None
        try:
            from tasks.explore.minigames.rewards import collect_result, has_pending_gold
            from tasks.explore.minigames.photo_marker import FIRE_LOOKOUTS, PHOTO_LOOKOUTS, observe_photo_marker

            fire_review = False

            if spec.id == 10113 and wind_review is not None and wind_review[0] is stop:
                from tasks.explore.minigames.wind_contact import checked_by_node, read_lower_tick

                if 0. <= time.monotonic() - wind_review[1] <= 6. and (
                        checked_by_node(self, stop) or read_lower_tick(self) is True):
                    self._mg_checked_wind = spec.id
                    logger.info('T06 pl=10113: verified the prior completion tick from the lower bank')
                    res = DONE
            elif (spec.type == 3 and game_lang() == 'cn'
                    and getattr(tgt, 'position', spec.pos[:2]) != spec.pos[:2]):
                from tasks.explore.minigames.purification_entry import inspect_purification

                res = inspect_purification(self, spec, stop)
                if res is None:
                    res = self._mg_play(spec, solver)
            elif (spec.type == 9 and spec.id in FIRE_LOOKOUTS and game_lang() == 'cn'
                  and getattr(tgt, 'position', None) == FIRE_LOOKOUTS[spec.id]):
                res = SKIP
                if (stop.position == tgt.position and self.is_in_main() and not self.appear(POPUP_CONFIRM)
                        and not self.is_flying()):
                    self._mg_dismount()
                    res = observe_photo_marker(self, spec)
                    fire_review = res == DONE
            elif (spec.type == 21 and spec.id in PHOTO_LOOKOUTS and game_lang() == 'cn'
                  and getattr(tgt, 'position', None) in PHOTO_LOOKOUTS.values()):
                res = SKIP
                if (stop.position == tgt.position == PHOTO_LOOKOUTS[spec.id] and self.is_in_main()
                        and not self.appear(POPUP_CONFIRM) and not self.is_flying()):
                    self._mg_dismount()
                    res = observe_photo_marker(self, spec)
            elif spec.id == 10195 and getattr(tgt, 'position', spec.pos[:2]) != spec.pos[:2]:
                from tasks.explore.minigames.camp_marker import CAMP_LOOKOUT, observe_camp_marker

                res = SKIP
                if (tgt.position == stop.position == CAMP_LOOKOUT and game_lang() == 'cn'
                        and self.is_in_main() and not self.appear(POPUP_CONFIRM) and not self.is_flying()):
                    self._mg_dismount()
                    res = observe_camp_marker(self, spec)
            elif has_pending_gold(self, spec):
                logger.info(f'T{spec.type:02d} pl={spec.id}: resuming earned three-star rewards')
                self._mg_dismount()
                res = collect_result(self, spec, gold=True)
                if spec.type == 14 and res != DONE:
                    # 13:36 (mg-altar7) PL12062: a flag set before the parent's 获取 (the challenge was then
                    # abandoned) found no chest. Only such a stale flag is dropped and replayed; one recorded after
                    # the finish keeps resuming at the reward site.
                    from tasks.explore.minigames.rewards import forget_gold

                    if forget_gold(self, spec):
                        res = self._mg_play(spec, solver)
                    else:
                        from tasks.explore.minigames.altar import _chests_gone

                        if _chests_gone(self, spec):
                            res = DONE
            else:
                res = self._mg_play(spec, solver)
            # T04 checks transfer to the opposite gate. T21 checks the found banner twice,
            # then a shutter press and automatic return to the world. T29 verifies both
            # objectives and the 0/1 -> 1/1 change at the treasure itself (PL11018).
            checked = fire_review or (spec.type in (7, 16) and self._mg_checked_totem == spec.id)
            checked = checked or (spec.type == 11 and spec.id == 20261 and game_lang() == 'cn'
                                  and self._mg_checked_grass == spec.id)
            checked = checked or (spec.type in (3, 12) and not spec.is_three_star and self._mg_checked_camp == spec.id)
            checked = checked or (spec.type == 28 and not spec.is_three_star and self._mg_checked_escort == spec.id)
            checked = checked or (spec.id == 10113 and self._mg_checked_wind == spec.id)
            # PL20243: the directly rewarded Wumi stayed at 1/1 across three frames.
            # Walking away for a radar check lost the evidence behind the player icon.
            checked = checked or (spec.type == 31 and self._mg_wumi_found)
            if res == DONE and self.chest_count == before_chests and spec.type not in (4, 21, 29) and not checked:
                here = getattr(getattr(self, 'minimap', None), 'position', None)
                if here is not None and math.dist(here, stop.position) > 25.0:
                    self._mg_move_to(spec.plane, spec.pos, threshold=11.5, allow_fly=not spec.forbid_fly, timeout=18.0)
                    self._mg_dismount()
                cleared = self._verify_minimap_icon_cleared(stop)
                if cleared is not True:
                    logger.warning(f'Minigame T{spec.type:02d} pl={spec.id}: no chest, icon cleared={cleared}')
                    res = FAILED
        except (GameTooManyClickError, GameStuckError) as e:
            # A single stuck/click-spammed challenge must never kill the whole WorldExplore task
            # (2026-12-11: T21 hammered MENU_BACK, tripped GameTooManyClickError 3x and halted all
            # exploration until human takeover). Clear the click record, recover, and fail just this stop.
            logger.warning(f'Minigame T{spec.type:02d} pl={spec.id}: {type(e).__name__}, failing this stop only')
            res = FAILED
            if hasattr(self.device, 'click_record_clear'):
                self.device.click_record_clear()
            self._mg_diag(spec, 'stuck')
        finally:
            if res == FAILED:
                self._mg_diag(spec, 'failed')
            race_exit = None
            if spec.type == 2 and self._mg_active_race is not None and res != DONE:
                from tasks.explore.minigames.race_result import wait_race_result

                try:
                    race_exit = wait_race_result(self, spec, self._mg_active_race)
                except (GameTooManyClickError, GameStuckError):
                    race_exit = False
                if race_exit is False:
                    logger.warning(f'T02 pl={spec.id}: race end unconfirmed, stopping this sweep')
                    self._mg_exit_unresolved = True
            self._mg_active_race = None
            if (race_exit is None and getattr(self, '_mg_exit_unresolved', False) is not True
                    and not self.is_in_main()):
                try:
                    from tasks.explore.minigames.mole import wait_mole_end

                    if spec.type != 24 or wait_mole_end(self, spec) is None:
                        self._mg_safe_exit()
                except (GameTooManyClickError, GameStuckError):
                    if hasattr(self.device, 'click_record_clear'):
                        self.device.click_record_clear()
                    if hasattr(self, 'ui_goto_main'):
                        self.ui_goto_main()
            # A failed challenge whose HUD is still up is ended here, where it was started. The stronghold (29)
            # is left at the end of the sweep, races (2) and moles (24) end by themselves above.
            if (res != DONE and spec.type not in (2, 24, 29) and race_exit is None
                    and getattr(self, '_mg_exit_unresolved', False) is not True):
                try:
                    if (self.is_in_main() and self._mg_hud_left() and not self.mg_abandon_challenge()):
                        self._mg_exit_unresolved = True
                except (GameTooManyClickError, GameStuckError):
                    if hasattr(self.device, 'click_record_clear'):
                        self.device.click_record_clear()
                    self._mg_exit_unresolved = True
        # A lower-tier reward can advance the regional total without
        # completing our separate three-star objective.
        changed = getattr(self, '_mg_changed_planes', None)
        if (changed is not None and spec.counts_for_exploration
                and (res == DONE or self.chest_count > before_chests)):
            changed.add(spec.plane)
        if spec.type == 29 and res != DONE:
            self._mg_unfinished_stronghold = spec
        self._mg_stats_record(spec, res)
        self._mg_tried = stop.target.key
        return res

    def _mg_playable(self, targets) -> list:
        """
        The targets without the scarecrow, as long as its defence has not been won once (scarecrow.PLAYED). Nothing is
        recorded.
        """
        from tasks.explore.minigames import scarecrow

        if scarecrow.PLAYED or not any(minigame_spec(t.ref).type == 23 for t in targets):
            return targets
        scarecrow.unplayed_log()
        return [t for t in targets if minigame_spec(t.ref).type != 23]

    def _mg_waiting_log(self, record, planes):
        """The spots left out of the sweep because their solver keeps losing them, by type"""
        waiting = {}
        for plane in planes:
            pid = MapPlane.find(plane).id
            for target in minigame_targets(pid) if pid in (100000, 101000) else ():
                if record.waits_for_solver(target):
                    waiting.setdefault(f'T{target.spawner:02d}', []).append(target.ref)
        if waiting:
            logger.attr('ChallengesWaitForSolver', waiting)

    def route_stop_tried(self, stop):
        return stop.target is not None and getattr(self, '_mg_tried', None) == stop.target.key

    # Combat squad
    # Seconds to run out of a fight before the squad is switched
    MG_TEAM_LEAVE_SECONDS = 20.

    def _mg_combat_squad_enabled(self) -> bool:
        # Chest plays its guarded chests here too, config.WorldExplore has the defaults there
        config = getattr(self, 'config', None)
        return config is not None and bool(
            config.cross_get('WorldExplore', 'WorldExplore', 'CombatSquad', default=True))

    def _mg_team_set(self):
        from tasks.tool.team import TeamSet

        return TeamSet(config=self.config, device=self.device)

    @contextmanager
    def mg_team_scope(self):
        """
        One sweep for the combat squad: mg_team_combat() switches it in once, the end of the outermost scope
        switches back. A wave script running sweep after sweep can hold the scope around all of them.
        """
        depth = vars(self).get('_mg_team_depth', 0)
        if depth == 0:
            self._mg_team_combat = False
        self._mg_team_depth = depth + 1
        try:
            yield
        finally:
            self._mg_team_depth = depth
        # Not after an error: the scheduler restarts the game, the squad to go back to stays in the team file
        if depth == 0:
            self.mg_team_restore()

    def mg_team_combat(self, targets) -> None:
        """
        Before the first challenge with a fight of a sweep: the strongest trio of the roster becomes the active
        squad (TeamSet.team_combat). Once per sweep, a failed switch is not tried again.
        """
        if getattr(self, '_mg_team_combat', False) or not self._mg_combat_squad_enabled():
            return
        fights = [t.ref for t in targets if minigame_has_fight(minigame_spec(t.ref))]
        if not fights:
            return
        self._mg_team_combat = True
        # T23: the birds go for the guarded post, a kibo that taunts turns them on the squad (scarecrow.py)
        from tasks.tool.team_kibo import TAUNT_KIBO
        prefer = TAUNT_KIBO if any(minigame_spec(ref).type == 23 for ref in fights) else ()
        logger.info(f'WorldMinigames: {len(fights)} challenges with a fight ahead (pl={fights[:6]}), '
                    f'switching to the combat squad{", taunting kibo first" if prefer else ""}')
        ok = False
        try:
            ok = self._mg_team_ready() and self._mg_team_set().team_combat(True, prefer=prefer)
        except (GameTooManyClickError, GameStuckError) as e:
            logger.warning(f'WorldMinigames: {type(e).__name__} while switching the squad')
            self.device.click_record_clear()
            self.ui_goto_main()
        if not ok:
            logger.warning('combat squad unavailable, fighting with the active squad')

    def _mg_team_ready(self) -> bool:
        """
        编队 opens neither in a fight nor inside a running challenge. Live 12-16 02:03 / 02:05: a game restart inside
        the T28 rescue PL20398 left its HUD (挑战目标, 重新挑战) and its fight on, the menu refused 编队 until
        GameTooManyClickError and 20399 / 20401 failed before they were reached. Run out of a fight for a while;
        a running challenge is no place to change squads, it is left to the solvers.

        Returns:
            bool: If on the world HUD, out of a fight, no challenge running

        Pages:
            in: any
            out: page_main
        """
        from tasks.base.page import page_main
        from tasks.combat.enemy import enemy_bars

        self.ui_ensure(page_main)
        clear = Timer(1., count=1)
        for _ in self.loop(skip_first=False, timeout=self.MG_TEAM_LEAVE_SECONDS):
            if self._mg_is_challenge_hud():
                logger.info('WorldMinigames: a challenge is running, the squad stays')
                return False
            if not self.is_in_main():
                clear.clear()
                self.ui_additional()
                continue
            if enemy_bars(self.device.image) or self.is_auto_fighting() or self.is_combo():
                clear.clear()
                self.field_retreat()
                continue
            if clear.start().reached():
                return True
        logger.info('WorldMinigames: still in a fight, the squad stays')
        return False

    def mg_team_restore(self) -> None:
        """At the end of a sweep: the squad that was active before the combat squad, also one left from a cut run."""
        from tasks.tool.team import combat_pending

        self._mg_team_combat = False
        # With CombatSquad turned off meanwhile as well: the player's squad comes back
        if not hasattr(self, 'config') or not combat_pending(self.config.config_name):
            return
        if getattr(self, '_mg_exit_unresolved', False) is True:
            logger.info('WorldMinigames: a challenge is still on, the combat squad stays until the next sweep')
            return
        from assets.explore.asset import MG_STRONGHOLD_TREASURE

        self.device.screenshot()
        if self._mg_is_challenge_hud() or self.appear(MG_STRONGHOLD_TREASURE):
            logger.info('WorldMinigames: a challenge is still on, the combat squad stays until the next sweep')
            return
        try:
            ok = self._mg_team_ready() and self._mg_team_set().team_combat(False)
        except (GameTooManyClickError, GameStuckError) as e:
            logger.warning(f'WorldMinigames: {type(e).__name__} while switching the squad back')
            self.device.click_record_clear()
            self.ui_goto_main()
            ok = False
        if not ok:
            logger.warning('WorldMinigames: the squad was not switched back, the next sweep does it')

    @team_sweep
    def sweep_minigame_types(
        self,
        types: Iterable[int],
        planes: Iterable[int] = (100000, 101000),
        record: Optional[RouteRecord] = None,
        limit: Optional[Timer] = None,
        scored_only: bool = False,
        region_mode: Optional[str] = None,
        regions: Optional[Iterable] = None,
    ):
        """
        Run a smart sub-region-ordered 3D aerial route sweeping uncompleted challenges of `types`
        across `planes`, updating the Overview Dashboard (`ExploreChallenge` & `ExploreOverall`) live.
        """
        from tasks.explore.region_plan import (
            ExplorePanelStore,
            active_focus_text,
            build_region_plan,
            filter_targets_by_regions,
            group_targets_by_decisions,
            log_region_plan,
            sync_explore_dashboard,
        )

        rec = record if record is not None else RouteRecord.for_config(self.config.config_name)
        cfg_mode, cfg_regions, _ = self._region_options()
        eff_mode = region_mode if region_mode is not None else cfg_mode
        eff_regions = regions if regions is not None else cfg_regions
        panel_store = ExplorePanelStore.for_config(getattr(self, 'config', None))
        t_list = [int(t) for t in types]
        # A first teleport normally loads this in map_init, after the
        # planner has already chosen a landing. PL11020's pin is 13m
        # above a disconnected shelf, so it needs the profile earlier.
        self.nav_mount_profile_load()

        def all_resting():
            if getattr(self, '_mg_exit_unresolved', False) is True:
                return True
            return (getattr(self, 'mg_rest_enabled', True)
                    and all(self.mg_stats().resting(t, time.time()) for t in t_list))

        for plane in planes:
            pid = MapPlane.find(plane).id
            if pid not in (100000, 101000):
                continue
            if (limit is not None and limit.reached()) or all_resting():
                break
            raw = minigame_targets(pid, types=t_list, scored_only=scored_only)
            panel_only = self._challenges_only()
            raw = [t for t in raw if not minigame_spec(t.ref).is_story
                   and (not panel_only or minigame_spec(t.ref).counts_for_exploration)]
            if eff_regions is not None or eff_mode is not None:
                raw = filter_targets_by_regions(pid, raw, region_mode=eff_mode, configured_regions=eff_regions)
            targets = rec.filter(raw)
            if 8 in t_list:
                from tasks.explore.minigames.tiles import tile_route_target

                targets = [tile_route_target(t) if t.spawner == 8 else t for t in targets]
            if 21 in t_list and self.nav_fly_has_stamina is not True and self.nav_fly_plane_allowed(plane=pid):
                from tasks.explore.minigames.photo import photo_route_target
                from tasks.explore.minigames.photo_marker import PHOTO_LOOKOUTS, photo_marker_target

                def photo_stop(t):
                    if t.spawner != 21:
                        return t
                    if t.ref in PHOTO_LOOKOUTS and game_lang() == 'cn' and self.nav_fly_has_stamina is False:
                        if self.nav_gate_at(pid, t.position):
                            return t
                        # A reached failure without blocked days is a prior
                        # pending marker or a normal visit. Retry at the site.
                        entry = rec.entries.get(t.key, {})
                        if entry.get('status') != 'failed' or entry.get('days'):
                            return photo_marker_target(t)
                    return photo_route_target(t)

                targets = [photo_stop(t) for t in targets]
            gates = self.nav_gates_closed(pid)
            targets = [t for t in targets if not any(g.covers(*t.position) for g in gates)]
            if (any(t in t_list for t in (2, 3, 9, 12, 13, 14, 16, 26, 28, 29, 31))
                    and self.nav_fly_has_stamina is not True
                    and self.nav_fly_plane_allowed(plane=pid)):
                from tasks.explore.minigames.escort import escort_route_target
                from tasks.explore.minigames.race_approach import race_route_target
                from tasks.explore.minigames.stronghold import stronghold_route_target
                from tasks.explore.minigames.wumi_shuffle import crate_route_target

                # The nest or the sign may have little space to land. Both
                # the original challenge and the staging point must be accessible.
                adjusted = {28: escort_route_target, 29: stronghold_route_target, 31: crate_route_target}
                if 28 in t_list and self.nav_fly_has_stamina is False and game_lang() == 'cn':
                    from tasks.explore.minigames.cage_entrance import entrance_target

                    adjusted[28] = lambda t: entrance_target(self, t)
                if 3 in t_list and self.nav_fly_has_stamina is False and game_lang() == 'cn':
                    from tasks.explore.minigames.purification_entry import purification_target

                    adjusted[3] = lambda target: purification_target(self, target)
                if 9 in t_list and self.nav_fly_has_stamina is False and game_lang() == 'cn':
                    from tasks.explore.minigames.fire_facing import fire_route_target
                    from tasks.explore.minigames.photo_marker import FIRE_LOOKOUTS, fire_marker_target

                    def fire_stop(target):
                        if target.ref not in FIRE_LOOKOUTS:
                            return fire_route_target(self, target)
                        entry = rec.entries.get(target.key, {})
                        # A pending tent is a reason to return to the bowls.
                        # A failed observation must not replace the ordinary route forever.
                        if (entry.get('status') in ('failed', 'unreachable')
                                and (entry.get('fails') == 2 or entry.get('days'))
                                and not self.nav_gate_at(pid, target.position)):
                            return fire_marker_target(target)
                        return fire_route_target(self, target)

                    adjusted[9] = fire_stop
                if 12 in t_list and self.nav_fly_has_stamina is False and game_lang() == 'cn':
                    from tasks.explore.minigames.camp_bank import bank_route_target
                    from tasks.explore.minigames.camp_marker import camp_marker_target

                    # Check the tent from outside a previously skipped camp.
                    # A confirmed pending marker permits a normal visit next time.
                    adjusted[12] = lambda t: (camp_marker_target(t) if t.ref == 10195
                                               and rec.entries.get(t.key, {}).get('status') == 'skipped'
                                               else bank_route_target(self, t))
                if 13 in t_list and self.nav_fly_has_stamina is False and game_lang() == 'cn':
                    from tasks.explore.minigames.monument_gap import monument_target

                    adjusted[13] = lambda target: monument_target(self, target)
                if 14 in t_list and self.nav_fly_has_stamina is False and game_lang() == 'cn':
                    from tasks.explore.minigames.altar_entry import stair_target

                    adjusted[14] = lambda target: stair_target(self, target)
                if 16 in t_list and self.nav_fly_has_stamina is False and game_lang() == 'cn':
                    from tasks.explore.minigames.totem_entry import totem_route_target

                    adjusted[16] = lambda target: totem_route_target(self, target)
                if 26 in t_list and self.nav_fly_has_stamina is False and game_lang() == 'cn':
                    from tasks.explore.minigames.herd_route import herd_route_target

                    adjusted[26] = lambda target: herd_route_target(self, target)
                if self.nav_fly_has_stamina is False:
                    adjusted[2] = race_route_target
                    if 29 in t_list and game_lang() == 'cn':
                        from tasks.explore.minigames.stronghold_ledge import nest_bank_target

                        adjusted[29] = lambda t: (nest_bank_target(self, t) if t.ref == 11020
                                                  else stronghold_route_target(t))
                targets = [adjusted[t.spawner](t) if t.spawner in adjusted else t for t in targets]
                targets = [t for t in targets if not any(g.covers(*t.position) for g in gates)]
            targets = self._mg_playable(targets)
            if not targets:
                logger.info(f'WorldMinigames: 0 remaining targets on {MapPlane.find(pid).cn} for types={t_list}')
                continue
            self.mg_team_combat(targets)
            if not self.bigmap_plane_set(pid):
                continue
            decisions = build_region_plan(
                pid,
                targets,
                panel_store=panel_store,
                region_mode=eff_mode,
                configured_regions=eff_regions,
            )
            log_region_plan('Challenge', pid, decisions, region_mode=eff_mode)
            if hasattr(self, 'config'):
                sync_explore_dashboard(
                    self.config,
                    rec,
                    panel_store=panel_store,
                    focus_text=active_focus_text(pid, decisions),
                )
            tps = self.world_teleports(pid)
            use_fly = self.nav_fly_plane_allowed(plane=pid) and self.nav_fly_has_stamina is not True
            buckets = group_targets_by_decisions(pid, targets, decisions)
            ordered_legs = []
            unreachable = []
            if use_fly:
                aerial_tps = self.world_open_sky_teleports(pid, tps)
                for _dec, reg_targets in buckets:
                    # PL10191 is planned like any other stop. The forced northern leg (幽湾白陵) landed
                    # on the valley grass 142 m under the island on all three live flights (12-15 06:04,
                    # 08:12), the nearest southern node (迹影崖谷·星脉节点) reached the island twice.
                    p_reg = plan_route(reg_targets, aerial_tps, plane=pid, walk=False, roads=False)
                    ordered_legs.extend(p_reg.legs)
                    unreachable.extend(p_reg.unreachable)
            else:
                walk_mesh = self.nav_walk(pid)
                for _dec, reg_targets in buckets:
                    p_reg = plan_route(reg_targets, tps, walk=walk_mesh, plane=pid)
                    ordered_legs.extend(p_reg.legs)
                    unreachable.extend(p_reg.unreachable)
            plan = RoutePlan(plane=pid, legs=ordered_legs, unreachable=unreachable)
            prev = self._collect_aerial_pass
            prev_detour = self.chest_detour
            self._collect_aerial_pass = use_fly
            # A distant HUD chest may be the challenge reward itself. Following its bearing
            # instead of the known coordinates interrupted a 37 m approach for 255 s at PL11006.
            self.chest_detour = True
            try:
                # The sixth failure may be in the middle of a leg. Stop before the next flight,
                # rather than walking to every remaining point only to skip it on arrival.
                self.route_run(plan, self.collect_minigame, record=rec, deadline=limit, enough=all_resting)
            finally:
                self._collect_aerial_pass = prev
                self.chest_detour = prev_detour
            rec.save()
            if hasattr(self, 'config'):
                sync_explore_dashboard(self.config, rec, panel_store=panel_store)
        return rec

    def _refresh_challenge_panels(self, record, planes):
        """Refresh only maps with a result since the pre-challenge audit."""
        from tasks.explore.panel import RegionExploreStats, audit_plane_explore_panel, reconcile_route_record

        if not planes or not self._auto_calibrate_enabled():
            return
        for plane in sorted(planes):
            if plane not in (100000, 101000):
                continue
            self.device.screenshot()
            if (not self.is_in_main() or self.appear(POPUP_CONFIRM) or self.is_field_combat()
                    or self.is_combo() or self._mg_is_challenge_hud()):
                logger.info('WorldMinigames: defer regional audit until the world HUD is clear')
                return
            # The panel reader persists the full snapshot. Leave unrelated
            # collections alone when reconciling this challenge-only pass.
            rows = audit_plane_explore_panel(self, plane)
            challenges = [
                RegionExploreStats(plane, row.region_id, row.region_cn, challenge=row.challenge)
                for row in rows if row.plane == plane and row.challenge is not None
            ]
            if challenges:
                reconcile_route_record(record, challenges, reopen_chest_on_sub100=False,
                                       reopen_done_min_age=4 * 3600., reopen_failed_min_age=900.)
                record.save()

    @team_sweep
    def sweep_easy_to_hard(
        self,
        planes: Iterable[int] = (100000, 101000),
        record: Optional[RouteRecord] = None,
        limit: Optional[Timer] = None,
        region_mode: Optional[str] = None,
        regions: Optional[Iterable] = None,
    ) -> RouteRecord:
        """
        Sweep all 27 open-world Exploration Challenge (`探索挑战`) types in progressive easy-to-hard
        tier order (`MINIGAME_EASY_TO_HARD_TIERS`) across `planes`.
        """
        rec = record if record is not None else RouteRecord.for_config(self.config.config_name)
        self._mg_changed_planes = set()
        self._mg_unfinished_stronghold = None
        self._mg_exit_unresolved = False
        # The kinds that clear first, one kind after the other; a kind that failed over and over today rests
        order = self.mg_stats().order(MINIGAME_EASY_TO_HARD_TIERS, time.time())
        # Sort stably inside the two groups. Optional field rewards have no bearing on the
        # regional challenge counter, even when e.g. a gate has the highest historical rate.
        candidates = {s.type for s in minigame_specs() if s.counts_for_exploration}
        if self._challenges_only():
            order = [ptype for ptype in order if ptype in candidates]
        else:
            order.sort(key=lambda ptype: ptype not in candidates)
        logger.info(f'Explore Challenges order: {order}')
        for ptype in order:
            if limit is not None and limit.reached():
                break
            logger.hr(f'Explore Challenges T{ptype:02d} (score {self.mg_stats().score(ptype):.2f})', level=1)
            self.sweep_minigame_types(
                [ptype],
                planes=planes,
                record=rec,
                limit=limit,
                region_mode=region_mode,
                regions=regions,
            )
            if self._mg_exit_unresolved:
                break
            if self.mg_stats().resting(ptype, time.time()):
                logger.warning(f'Explore Challenges T{ptype:02d} failed {self.mg_stats().types[ptype]["failed_today"]} '
                               f'times today without a clear, it rests until the next server day')
        self._mg_waiting_log(rec, planes)
        changed, self._mg_changed_planes = self._mg_changed_planes, None
        last, self._mg_unfinished_stronghold = self._mg_unfinished_stronghold, None
        if self._mg_exit_unresolved:
            return rec
        if last is not None:
            from tasks.explore.minigames.stronghold import leave_unfinished

            if not leave_unfinished(self, last):
                from assets.explore.asset import MG_STRONGHOLD_TREASURE

                if self.appear(MG_STRONGHOLD_TREASURE):
                    logger.info(f'T29 pl={last.id}: stronghold still active, deferring the panel check')
                    return rec
        self._refresh_challenge_panels(rec, changed)
        return rec
