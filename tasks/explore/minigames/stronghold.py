"""T29 奇波群落. First clear the groups, then recover the stronghold's own treasure."""
from __future__ import annotations

import math
import re
import time

import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import MG_STRONGHOLD_TREASURE, MG_SUBMAP_CHALLENGE_CHECK  # noqa: F401, the bank and tests
from module.base.lang import game_lang, on_lang_change
from module.ocr.ocr import Ocr
from tasks.combat.enemy import enemy_bars
from tasks.combat.field import FIELD_REFUSED
from tasks.explore.minigames.data import minigame_specs
from tasks.map.keywords import WorldInteraction_30, WorldInteraction_120, WorldInteraction_124
from tasks.map.route.objects import load_objects
from tasks.map.world.world import DONE, FAILED, SKIP

# Levels of the guards as their bars showed them live. They are no constant of the tables: world_difficulty_obj_level
# gives monster levels by the map's chosen difficulty and a strategy group no spawner of these camps names.
# PL20091 12-15 01:03: three Lv.60 迅狼 at full HP while the squad fell to 2651/3973; PL20092 12-14 15:46: Lv.68 迅狼
# nearly full after two bouts, squad at 2149/3904
GUARD_LEVELS = {20091: 60, 20092: 68}
# The squad's mean level may be this far under the guards' and still take the fight
SQUAD_MARGIN = 5
# Strongholds whose guards hover in view without ever attacking: the bout is provoked (stronghold_provoke.py)
PROVOKE = (11024, 20093)
PROVOKE_BOUTS = 3
# Strongholds whose flying group can be out of view at the nest: a camera sweep before the visit fails
SWEEP = (11020,)
SWEEPS = 2
# Screenshots in a row with another kibo's plate beside a running challenge before it is left alone
PAUSE_FRAMES = 3
PAUSE_SECONDS = 1.5
# Bouts that end on their time limit with the fight still on screen: a live fight, not an inconclusive encounter.
# PL20092 12-16 16:31:54: the third 24 s bout ended at combo 471, 171k damage, the squad at full HP, and the old
# three-bout bound left the visit. That many of them don't count toward that bound
LIVE_BOUTS = 6
# Claims once every group is cleared, each after flying back to the nest (claim_cleared)
CLAIM_TRIES = 3
# PL11025: bank views interrupted by the attacking bird, read again before the visit ends
BANK_LOOKS = 3
# PL11025: plain bouts from the bank once its views are spent (the bird engages on its own)
BANK_FIGHTS = 6
# Seconds off the main page (a cut-in, a dimmed HUD) before a stronghold visit ends
AWAY_SECONDS = 5.
# Metres a bounded visit may walk to the next spawn, 32 by default. PL11017 12-19 06:51: 3/4 with its fourth spawn
# 34 m from the nest
REACH = {11017: 40.}
# Extra rounds of every spawn once each was looked at and a group is still out
ROUNDS = 1
# PL11017: star-links tried on its passive last group per visit (stronghold_catch.py)
PASSIVE_CATCHES = 2
# Seconds of a visit, 220 by default. The elite bird nests (groups 5362/5364, one 16-21 m below the nest): PL20256
# 12-19 12:55:23 ran out its 220 s at 1/2 with the fight still on (live 4/6)
VISIT_SECONDS = {11017: 420., 11024: 420., 11025: 420., 20093: 420., 20094: 420., 20256: 420., 20320: 420.}
# PL11020: where the route's link jump from the branch lands on the nest
NEST_LANDING = (120.35, -359.75)
# Walks back to the nearest spawn when a fight drifted more than 32 m off them
WALKBACKS = 2
OCR_STRONGHOLD_GROUPS = Ocr((164, 249, 207, 277), name='OCR_STRONGHOLD_GROUPS')
OCR_STRONGHOLD_TREASURE = Ocr((138, 279, 180, 305), name='OCR_STRONGHOLD_TREASURE')
# The two objective rows of the HUD by the language of the game: the counters right of the labels, and the y of each
# row's tick circle (callers name the rows by their CN y, 263 and 291). JP 群落内のキボを掃討 / キボの宝物を探す are
# longer and their rows 1 and 5 px lower (live 12-20, PL11021)
HUD_LAYOUT = {
    'cn': ((164, 249, 207, 277), (138, 279, 180, 305), {}),
    'jp': ((206, 252, 252, 278), (192, 284, 240, 310), {263: 264, 291: 296}),
}
_HUD_ROWS = {}


@on_lang_change
def _hud_lang(lang):
    groups, treasure, rows = HUD_LAYOUT.get(lang, HUD_LAYOUT['cn'])
    OCR_STRONGHOLD_GROUPS.area = groups
    OCR_STRONGHOLD_TREASURE.area = treasure
    _HUD_ROWS.clear()
    _HUD_ROWS.update(rows)


_hud_lang(game_lang())


def _counter(raw, total):
    # PL11018: the slash of the completed green 3/3 compresses to 313.
    match = re.fullmatch(r'([0-9])[/／1]([0-9])', raw.replace(' ', ''))
    if match and int(match[2]) == total and int(match[1]) <= total:
        return int(match[1])
    return None


def _checked(image, y):
    y = _HUD_ROWS.get(y, y)
    red, green, blue = np.moveaxis(image[y - 9:y + 10, 35:53].astype(np.int16), 2, 0)
    return np.count_nonzero((green > 120) & (green - red > 45) & (green - blue > 8)) >= 60


def progress(ui, groups, spec=None, raw=None):
    # PL20322: the white heading against a sunlit rock scored .699–.746; PL20094 12-19 06:47 against snow it matched
    # on 1 of 15 frames while the treasure label and both counts read on every one. The heading is not required:
    # the treasure label, both objective counts in their n/total form and the completion ticks must agree.
    if not ui.appear(MG_STRONGHOLD_TREASURE):
        return None
    image = ui.device.image
    cleared = _counter(OCR_STRONGHOLD_GROUPS.ocr_single_line(image), groups)
    found = _counter(OCR_STRONGHOLD_TREASURE.ocr_single_line(image), 1)
    if (cleared is None and found is not None and groups == 1 and spec is not None and spec.id in (11020, 11021)
            and _checked(image, 263)):
        from tasks.explore.minigames.stronghold_count import read_green_count

        cleared = _counter(read_green_count(image, spec), groups)
    if cleared is None or found is None:
        return None
    if raw is not None:
        raw.extend((cleared, found))
    if (cleared == groups) != _checked(image, 263) or bool(found) != _checked(image, 291):
        return None
    return cleared, found


def _objectives(ui, spec, groups):
    if spec.id in (11020, 11021):
        return progress(ui, groups, spec)
    return progress(ui, groups)


def _after_animation(ui, spec, deadline):
    """Wait for the two objective rows after a bout times out with the world hidden."""
    from assets.base.popup.asset import GET_REWARD
    from tasks.explore.minigames.camps import _close_plate, _protected

    left = min(7., deadline - time.monotonic())
    if left <= 0. or ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD) or ui.is_world_dead():
        return FAILED
    # 15:41:25. The first world frame after the close-up still lacked
    # a readable tracker; the next displayed 1/1 and 0/1 over the nest.
    for _ in ui.loop(skip_first=False, timeout=left):
        if (time.monotonic() >= deadline or ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD)
                or ui.is_world_dead()):
            return FAILED
        if not ui.is_in_main():
            continue
        if _protected(ui) or _close_plate(ui.device.image):
            return SKIP
        if ui.is_mounted() or ui.is_flying():
            return FAILED
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (not fix.local or fix.plane != spec.plane or fix.position is None
                or not (fix.similarity >= .68 and fix.inlier >= .42)):
            continue
        if not math.dist(fix.position, spec.pos[:2]) <= spec.range or ui.nav_gate_at(spec.plane, fix.position):
            return FAILED
        if _objectives(ui, spec, 1) == (1, 0) and time.monotonic() < deadline:
            # Start the ordinary pair from scratch. No reward or movement here.
            return 'observe'
    return FAILED


def leave_unfinished(ui, spec):
    """A live stronghold can block Home even after a restart. Leave it at the end of the sweep."""
    from tasks.map.bigmap.bigmap import BigmapUnavailable

    if spec.type != 29 or game_lang() != 'cn' or not ui.teleports_activated:
        return False
    groups = len(spec.objects_by_tag('monster'))
    previous = None
    for _ in ui.loop(skip_first=False, timeout=6.):
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_flying():
            return False
        if ui.is_field_combat() or ui.is_combo():
            previous = None
            continue
        state = _objectives(ui, spec, groups)
        if state is None or state[1]:
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (fix.position is None or fix.plane != spec.plane or not fix.local
                or fix.similarity < .68 or fix.inlier < .42 or math.dist(fix.position, spec.pos[:2]) > spec.range):
            return False
        if previous and previous[0] == state and math.dist(previous[1], fix.position) <= .45:
            break
        previous = state, fix.position
    else:
        return False
    # 1010012 lands inside PL20320. Avoid entering another stronghold
    # too, and skip cross-map destinations and scene transitions.
    camps = [s for s in minigame_specs(spec.plane) if s.type == 29]
    nodes = [node for node in ui.world_teleports(spec.plane)
             if node in ui.teleports_activated and node.kind in ('star_node', 'simple_node')
             and node.plane_id == node.arrival_plane_id == spec.plane
             and all(math.dist(node.landing, camp.pos[:2]) > camp.range + 5. for camp in camps)]
    if not nodes:
        return False
    node = min(nodes, key=lambda n: (n.region_id != spec.region, math.dist(n.landing, fix.position)))
    logger.info(f'T29 pl={spec.id}: leave unfinished challenge at {state} via {node.cn}')
    try:
        # A nearby guard can still be on screen without a combo. Never
        # run to break aggro if a teleport is refused at task handoff.
        if not ui._teleport_state(node) or not ui._teleport_confirm(max_clicks=1):
            if not ui.appear(POPUP_CONFIRM) and not ui.is_in_main():
                ui.ui_goto_main()
            return False
    except BigmapUnavailable:
        return False
    ui.view = None
    ui.map_init(node.arrival_plane, node.landing)
    ui.nav_height_set(node.landing_height, node.landing)
    clear = 0
    for _ in ui.loop(skip_first=False, timeout=8.):
        if ui.appear(POPUP_CONFIRM):
            return False
        if (not ui.is_in_main() or ui._mg_is_challenge_hud() or ui.appear(MG_STRONGHOLD_TREASURE)
                or ui.is_field_combat() or ui.is_combo()):
            clear = 0
            continue
        fix = ui.minimap.update(ui.device.image, rotation=False)
        landed = (fix.position is not None and fix.plane == spec.plane and fix.local
                  and fix.similarity >= .68 and fix.inlier >= .42 and math.dist(fix.position, node.landing) < 5.)
        clear = clear + 1 if landed else 0
        if clear >= 2:
            return True
    return False


def _other_interactions(spec, target):
    """Exclude competing interactions, including eggs which can share a nest with the treasure."""
    obstacles = []
    objects = load_objects(spec.plane)
    for category, rows in objects.objects.items():
        for x, z, y, ident, spawner, *_ in rows:
            # 550000 is a decorative egg without interactions. The adjacent 550001
            # and 55201x are collectible eggs, world_interact 30 (1 m).
            if ident == spec.wm_id or spawner == 550000:
                continue
            if math.dist((x, z), target[:2]) <= 4.5 and abs(y - target[2]) <= 2.5:
                radius = WorldInteraction_30.range if category == 'kibo_egg' else 2.0
                obstacles.append(((x, z), radius + 0.3))
    for other in minigame_specs(spec.plane):
        if math.dist(other.pos[:2], target[:2]) > other.range + 5:
            continue
        for obj in other.objects:
            if other.id == spec.id and (obj.spawner in (6040908, 6040909) or obj.tag == 'monster'):
                continue
            x, z, y = other.object_world_pos(obj)
            if math.dist((x, z), target[:2]) <= 4.5 and abs(y - target[2]) <= 2.5:
                obstacles.append(((x, z), 2.3))
    return obstacles


def approach_point(target, obstacles):
    """Pick a point on the free side, inside the 2 m range but outside neighbouring prompts."""
    if not obstacles:
        return target
    x, z, y = target
    options = [(x + math.sin(i * math.pi / 12), z + math.cos(i * math.pi / 12), y) for i in range(24)]
    return max(options, key=lambda p: min(math.dist(other, p[:2]) - r for other, r in obstacles))


def _position(ui, spec, target, obstacles):
    fix = ui.minimap.update(ui.device.image, rotation=False)
    here = fix.position
    if (here is None or fix.plane != spec.plane or not fix.local
            or fix.similarity < 0.68 or fix.inlier < 0.42):
        return None
    height = ui.nav_height_here(here)
    if height is None or abs(height - target[2]) > 1.6:
        return None
    clearance = min((math.dist(here, other) - r for other, r in obstacles), default=math.inf)
    if clearance <= 0:
        return None
    # PL11021: 16 fresh readings gave 1.42–1.44 m to the treasure and
    # 1.92–1.94 m to the nearby egg. Keep 0.5 m inside the actual 2 m action
    # radius only when also at least 0.5 m outside every buffered obstacle.
    radius = 1.4
    if spec.objects_by_spawner(6040909) and obstacles and clearance >= 0.5:
        radius = min(WorldInteraction_120.range, WorldInteraction_124.range) - 0.5
    if math.dist(here, target[:2]) > radius:
        return None
    return here


def _treasure_row(image, rows=None):
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    # ？？？ is an actual 2 m action-77 row (world_interact 124). The unrelated
    # 神秘的蛋？？ is action 12. Do not select either row if there is more than one.
    if rows is None:
        rows = OCR_MG_INTERACT.detect_and_ocr(image)
    if len(rows) != 1:
        return None
    row = rows[0]
    x, y = row.center
    if not 774 <= x <= 920 or abs(y - 364) > 10:
        return None
    text = row.ocr_text.replace(' ', '').replace('？', '?')
    for action in (WorldInteraction_120, WorldInteraction_124):
        if action.action == 77 and action.range == 2 and text == action.cn.replace('？', '?'):
            return action.id, row.button
    return None


def _combat(ui):
    return bool(ui.is_field_combat() or ui.is_combo() or enemy_bars(ui.device.image))


def _dry_height(mesh, here):
    """Only trust a single dry surface under the proposed standing point."""
    from tasks.map.route.navmesh import WATER_TAG

    triangles = [t for t in mesh.candidates(here) if mesh.contains(t, here)]
    if not triangles or any(mesh.tags[t] == WATER_TAG for t in triangles):
        return None
    heights = [float(mesh.height(t, here)) for t in triangles]
    return heights[0] if max(heights) - min(heights) <= .8 else None


def stronghold_route_target(target):
    """Approach a distant nest from dry ground, preserving the original route identity."""
    from dataclasses import replace

    from tasks.explore.minigames.data import minigame_spec
    from tasks.map.route.walk import load_walk

    spec = minigame_spec(target.ref)
    if (not spec or target.kind != 'minigame' or target.spawner != 29
            or spec.type != 29 or spec.plane != target.plane or spec.forbid_fly
            or target.position != spec.pos[:2] or target.height != spec.pos[2]):
        return target
    if spec.id == 11024 and game_lang() == 'cn':
        from tasks.explore.minigames.stronghold_bank import island_target

        return island_target(target)
    treasure = spec.objects_by_spawner(6040908, 6040909)
    guards = spec.objects_by_tag('monster')
    if len(treasure) != 1 or not guards or any(o.spawner != 99010 for o in guards):
        return target
    nest = spec.object_world_pos(treasure[0])
    # PL20090: the route marker is on a ridge 27.8m away. PL20259:
    # it is 14.9m away beside sleeping wild kibo. Keep nearby approaches.
    if math.dist(spec.pos[:2], nest[:2]) < 14.:
        return target
    mesh = getattr(load_walk(spec.plane), 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return target
    obstacles = _other_interactions(spec, nest)
    point = approach_point(nest, obstacles)
    floor = _dry_height(mesh, point[:2])
    if (floor is None or abs(floor - nest[2]) > 1.6
            or any(math.dist(point[:2], other) <= radius for other, radius in obstacles)):
        return target
    spawns = [spec.object_world_pos(o) for o in guards]
    candidates = []
    for deg in range(0, 360, 15):
        angle = math.radians(deg)
        p = round(nest[0] + 4. * math.cos(angle), 2), round(nest[1] + 4. * math.sin(angle), 2)
        if math.dist(p, spec.pos[:2]) > spec.range - 2.:
            continue
        clearance = min(math.dist(p, guard[:2]) for guard in spawns)
        if clearance < 5. or any(math.dist(p, other) < radius + 1.5 for other, radius in obstacles):
            continue
        height = _dry_height(mesh, p)
        if height is not None and abs(height - nest[2]) <= 1.5:
            candidates.append((abs(height - nest[2]), -clearance, p, height))
    for _, _, p, height in sorted(candidates):
        # Leave space for the actual landing, then require a short directed
        # walk without a jump or drop to the side clear of other prompts.
        neighbours = (_dry_height(mesh, (p[0] + dx, p[1] + dz))
                      for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)))
        if any(h is None or abs(h - height) > 1. for h in neighbours):
            continue
        route = mesh.route(p, point[:2], heights=(height, floor), radius=.6)
        if route.status != 'mesh' or not route.points or any(hasattr(q, 'kind') for q in route.points):
            continue
        length = sum(math.dist(a, b) for a, b in zip([p, *route.points], route.points))
        if length <= math.dist(p, point[:2]) + 1. and not any(
                math.dist(p, other) < radius + 1.5 for other, radius in _other_interactions(spec, (*p, height))):
            return replace(target, position=p, height=height)
    return target


def _nest_path(ui, spec, here, point):
    """Verify a longer on-foot re-entry, never use a guessed layer to authorise an interaction."""
    mesh = getattr(ui.nav_walk(spec.plane), 'mesh', None)
    if mesh is None or mesh.vertex_y is None:
        return False
    # PL11021 at 10:08:17: the marker height was 172.66 m, but the
    # only walkable layer at the actual landing was 159.2 m (nest 159.8).
    height = _dry_height(mesh, here)
    if height is None or abs(height - point[2]) > 3.:
        return False
    route = mesh.route(here, point[:2], heights=(height, point[2]), radius=1.3)
    if route.status != 'mesh' or not route.points:
        return False
    # PL11021 and PL20094 have a small jump into the nest. Never drop
    # onto a lower floor or circle the entire cliff to look for a HUD.
    length = 0.
    prev = here
    for pos in route.points:
        if hasattr(pos, 'kind') and (pos.kind not in ('jump', 'step') or abs(pos.height) > 1.6):
            return False
        if not ui.nav_flight_clear_of_gates(spec.plane, prev, pos):
            return False
        length += math.dist(prev, pos)
        prev = pos
    return length <= math.dist(here, point[:2]) + 6.


def _upper_bank(ui, spec, here):
    """PL11025 has a lower cave and a separate nest on a small rock. Stop on the approach bank."""
    from tasks.explore.minigames.cage_route import _samples, _stable_position
    from tasks.explore.minigames.stronghold_bank import TRUNK, clear_trunk
    from tasks.map.control.waypoint import Waypoint
    from tasks.map.route.navmesh import WATER_TAG

    dest = (-74., 559.)
    fresh = _stable_position(ui, spec.plane)
    if (fresh is None or math.dist(here, fresh) > .45 or math.dist(fresh, spec.pos[:2]) > 2.5
            or ui.is_mounted() or not ui.nav_flight_clear_of_gates(spec.plane, fresh, dest)):
        return False
    mesh = getattr(ui.nav_walk(spec.plane), 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return False
    # The marker is at 280.76 m. The observed landing was on the 267 m bank,
    # with a 101 m cavern underneath. The nest itself has no walkable link.
    tracked = ui.nav_height_here(fresh)
    if tracked is None or min(abs(tracked - spec.pos[2]), abs(tracked - 267.)) > 1.5:
        return False
    if math.dist(fresh, TRUNK) <= .25:
        fresh = clear_trunk(ui, spec, ui.nav_walk(spec.plane), fresh)
        if fresh is None or not ui.nav_flight_clear_of_gates(spec.plane, fresh, dest):
            return False
    bank_height = None
    for point in (fresh, *_samples(fresh, dest, .5)):
        # Water at 101.24 m is underneath this path. Reject water or a
        # second close surface anywhere on the upper route.
        upper = [(y, mesh.tags[t]) for t in mesh.candidates(point)
                 if mesh.contains(t, point) and (y := mesh.height(t, point)) > 250.]
        if not upper or any(tag == WATER_TAG or abs(y - 267.) > .85 for y, tag in upper):
            return False
        if bank_height is None:
            bank_height = upper[0][0]
    route = mesh.route(fresh, dest, heights=(267., 267.), radius=.6)
    if (route.status != 'mesh' or len(route.points) != 1 or hasattr(route.points[0], 'kind')
            or math.dist(route.points[0], dest) > .6 or _other_interactions(spec, (*dest, 267.))):
        return False
    # Keep the walk on the verified leg without replanning towards the
    # nest. A successful walk permits another HUD read only.
    wp = Waypoint(dest, threshold=1.2, speed='walk', timeout=18., precise=True,
                  expected_end=[check for check, _ in ui.world_interrupts()])
    logger.info(f'T29 pl={spec.id}: approach the upper bank from {fresh} towards {dest}')
    # The marker floats 14 m above the surveyed walk. Track the measured
    # ground layer during this leg so the next location can be checked.
    ui.nav_height_set(bank_height, fresh)
    with ui.joystick:
        return ui._goto(wp, end=True) == ['arrive']


def _reenter(ui, spec, target):
    """An arrival at the route marker can leave the nest outside the objective trigger."""
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (fix.position is None or not fix.local or fix.plane != spec.plane
            or fix.similarity < .68 or fix.inlier < .42):
        return False
    if spec.id == 11024 and game_lang() == 'cn':
        from tasks.explore.minigames.stronghold_bank import island_entry

        return island_entry(ui, spec, fix.position)
    distance = math.dist(fix.position, target[:2])
    if not 2.5 < distance <= 21. or math.dist(fix.position, spec.pos[:2]) > spec.range:
        return False
    if spec.id == 11025 and game_lang() == 'cn':
        return _upper_bank(ui, spec, fix.position)
    point = approach_point(target, _other_interactions(spec, target))
    if distance <= 8.:
        height = ui.nav_height_here(fix.position)
        if (height is None or abs(height - target[2]) > 3.
                or not ui.nav_flight_clear_of_gates(spec.plane, fix.position, point[:2])):
            return False
    elif not _nest_path(ui, spec, fix.position, point):
        logger.info(f'T29 pl={spec.id}: no short same-layer path to the nest from {fix.position}')
        return False
    logger.info(f'T29 pl={spec.id}: recheck the objective near the nest from {fix.position}, {distance:.1f}m')
    ui._mg_move_to(spec.plane, point, threshold=1.5 if distance <= 8. else 3.,
                   speed='walk' if distance <= 8. else 'run', allow_fly=False,
                   timeout=9. if distance <= 8. else 20.)
    return True


def _claim_stop(ui, spec):
    """
    The real stops after every group is cleared: a special kibo or a close plate (SKIP), an unskippable popup
    (FAILED). Everything else is retried by claim_cleared.
    """
    from tasks.explore.minigames.camps import _close_plate, _protected

    if ui.appear(POPUP_CONFIRM):
        return FAILED
    if _protected(ui) or _close_plate(ui.device.image):
        return SKIP
    return None


def claim_cleared(ui, spec, target, groups):
    """
    Every group is cleared: claim the treasure, retried up to CLAIM_TRIES times. PL20320 12-19 reached 2/2 three
    times and lost the claim to a different refusal each time (no rock fix, 45 m off the pad, a fight drifting 52 m
    away). Only the real stops end it: a special kibo or a close plate, an unskippable popup (_claim_stop), leaving
    the challenge range, the HUD lost back at the nest, and flight forbidden by the challenge when walking does not
    get there. Anything else fights an attacker at the nest, flies back to the nest and claims again.

    Returns:
        str: DONE, SKIP or FAILED
    """
    from tasks.explore.minigames.stronghold_edge import plain_bout

    for attempt in range(CLAIM_TRIES):
        result = _claim(ui, spec, target, groups)
        if result in (DONE, SKIP):
            return result
        stop = _claim_stop(ui, spec)
        if stop:
            return stop
        if attempt == CLAIM_TRIES - 1:
            break
        if ui.is_in_main() and _combat(ui):
            # PL20091 12-16 20:31:53: 3/3, an attacker at the nest stopped the claim. The bout keeps its protections
            logger.info(f'T29 pl={spec.id}: all groups cleared, fighting an attacker at the nest before the claim')
            # The plain bout: a special kibo, a protected kibo or a close plate ends it at once, a wild kibo that
            # wanders in is never attacked
            fought = plain_bout(ui, spec, 30.)
            if fought in FIELD_REFUSED:
                return SKIP
        fix = ui.minimap.update(ui.device.image, rotation=False)
        here = fix.position
        if here is None or not ui.is_in_main():
            continue
        if math.dist(here, spec.pos[:2]) > spec.range:
            logger.info(f'T29 pl={spec.id}: out of the challenge range at {here}, leaving the claim')
            return FAILED
        # PL11021 12-20 15:18:09: 1.36 m from the treasure but on the floor 20 m below the nest ledge, no treasure row.
        # The reach check (height included) decides, not the flat distance alone
        obstacles = _other_interactions(spec, target)
        if math.dist(here, target[:2]) > 3. or _position(ui, spec, target, obstacles) is None:
            if spec.forbid_fly:
                ui._mg_move_to(spec.plane, target, threshold=3., speed='run', allow_fly=False, timeout=24.)
            else:
                logger.info(f"T29 pl={spec.id}: claim {attempt + 1}/{CLAIM_TRIES} not taken at {here}, "
                            f"back to the nest")
                ui._mg_move_to(spec.plane, target, threshold=3., allow_fly=True, timeout=40.)
            stop = _claim_stop(ui, spec)
            if stop:
                return stop
        if _objectives(ui, spec, groups) is None and not ui._mg_is_challenge_hud():
            logger.info(f'T29 pl={spec.id}: no challenge HUD back at the nest, leaving the claim')
            return FAILED
    return FAILED


def _claim(ui, spec, target, groups):
    obstacles = _other_interactions(spec, target)
    point = approach_point(target, obstacles)
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (fix.position is None or fix.plane != spec.plane or not fix.local
            or fix.similarity < .68 or fix.inlier < .42):
        return FAILED
    if spec.id == 11015 and game_lang() == 'cn':
        from tasks.explore.minigames.stronghold_west import west_nest_return

        returned = west_nest_return(ui, spec, fix, target, point, obstacles, groups)
        if isinstance(returned, str):
            return returned
        if returned is not None:
            fix = returned
    # PL11021: the detour around a tree ended 6m from the treasure, after spending
    # the whole timeout walking to the first bend. Approach the nest in two stages.
    jump_start = False
    if spec.id == 11020 and game_lang() == 'cn':
        from tasks.explore.minigames.stronghold_return import START, START_FROM

        # 12-15 11:53:30: the run to the nest crossed the branch jump, reached the nest at (118.69, -358.23) and ran
        # on off the branch to (121.65, -361.16). Within reach of the jump start the verified jump is the only way.
        jump_start = math.dist(fix.position, START) <= START_FROM
    if math.dist(fix.position, point[:2]) > 8. and not jump_start:
        ui._mg_move_to(spec.plane, point, threshold=3.0, speed='run', allow_fly=False, timeout=24.)
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or _combat(ui):
            return FAILED
        after = ui.minimap.update(ui.device.image, rotation=False).position
        if after is not None and math.dist(after, point[:2]) > 8. and not spec.forbid_fly:
            # PL11024 12-19 08:20:31: 2/2, the fight had ended on the layer below the island, 'no way to its layer' on
            # foot. Fly to the nest
            logger.info(f'T29 pl={spec.id}: all groups cleared, no way on foot from {after}, flying to the nest')
            ui._mg_move_to(spec.plane, point, threshold=3.0, allow_fly=True, timeout=40.)
            if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or _combat(ui):
                return FAILED
        if ui.field_special_kibo() is not None or ui.field_kibo_plates():
            return SKIP
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (fix.position is None or not fix.local or fix.similarity < .68 or fix.inlier < .42
                or math.dist(fix.position, point[:2]) > 8.):
            return FAILED
    landing_check = None
    if spec.id == 11020 and game_lang() == 'cn':
        from tasks.explore.minigames.stronghold_return import LANDING_M, NO_JUMP, check_landing, nest_jump_return

        crossed = nest_jump_return(ui, spec, fix, target, point, obstacles, groups)
        if crossed in (NO_JUMP, FAILED, None):
            crossed = FAILED
            here = ui.minimap.update(ui.device.image, rotation=False).position
            if ui.is_in_main() and not ui.appear(POPUP_CONFIRM) and not _combat(ui) and here is not None:
                if math.dist(here, point[:2]) > 3.:
                    # 12-16 18:21:26: from 16 m the run to the nest planned the route's link jump (2.2 m, +1.4 m) and
                    # landed at (118.6, -358.1) beside the egg; walking pace plans no jump. 18:22:12 the verified jump
                    # was refused on a fix 0.3 m off its start. Take the arrival's own route; 20:33:46 the run on to
                    # the standing point left the nest again, so it arrives on the landing (LANDING_M)
                    logger.info('T29 pl=11020: verified jump not taken, the route to the nest with its link jump')
                    # 12-19 11:10:22: the link landed at (119.31, -357.36) and the run's last leg to the standing point
                    # carried on off the nest. The run ends at the link's own landing, the jump is its last leg
                    landing = (*NEST_LANDING, point[2])
                    ui._mg_move_to(spec.plane, landing, threshold=LANDING_M, speed='run', allow_fly=False, timeout=20.)
                # 12-19 06:44:15: the verified crossing was judged failed with the character on the nest at
                # (119.49, -358.86), 0.75 m from the treasure. On the nest only the short walk to the standing point
                if _position(ui, spec, target, obstacles) is None and ui.is_in_main() and not _combat(ui):
                    ui._mg_move_to(spec.plane, point, threshold=.5, speed='walk', allow_fly=False, timeout=6.)
                if _position(ui, spec, target, obstacles) is not None:
                    crossed = 'arrive'
        if crossed in (FAILED, SKIP):
            return crossed
        if crossed == 'arrive':
            landing_check = check_landing
    if landing_check is None and not ui._mg_move_to(
            spec.plane, point, threshold=.65, speed='walk', allow_fly=False, timeout=12.):
        if ui.is_in_main() and _position(ui, spec, target, obstacles) is None and not spec.forbid_fly \
                and spec.id != 11020 and not _combat(ui):
            # PL11024 12-19 11:22:43: 2/2, the walk to the treasure stuck 4.3 m short. Fly the rest
            logger.info(f'T29 pl={spec.id}: the walk to the treasure stuck, flying there')
            ui._mg_move_to(spec.plane, point, threshold=.65, allow_fly=True, timeout=30.)
        if not ui.is_in_main() or _position(ui, spec, target, obstacles) is None:
            return FAILED
    pin = None
    if spec.id in (20090, 20322) and game_lang() == 'cn' and groups == 3 and not obstacles:
        from tasks.explore.minigames.stronghold_pin import NestPin

        pin = NestPin()
    previous = None
    for _ in ui.loop(skip_first=False, timeout=8.):
        if landing_check:
            stop = landing_check(ui)
            if stop:
                return stop
        elif not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or _combat(ui):
            return FAILED
        elif ui.field_special_kibo() is not None or ui.field_kibo_plates():
            return SKIP
        here = _position(ui, spec, target, obstacles)
        if here is None and pin is None:
            # PL20320 12-19 20:07:37: at (336.12, -116.66), 0.78 m from the treasure, after the fight on the layer
            # below the tracked height was stale and three claims were refused. The treasure row is the game's own
            # word that the treasure is in reach
            near = ui.minimap.update(ui.device.image, rotation=False).position
            clear = near is not None and all(math.dist(near, other) > r for other, r in obstacles)
            if clear and math.dist(near, target[:2]) <= 2. and _treasure_row(ui.device.image) is not None:
                here = near
        if here is None or _objectives(ui, spec, groups) != (groups, 0):
            previous = None
            if pin is not None:
                pin.previous = None
            continue
        row = pin.read(ui, spec, here, target) if pin is not None else _treasure_row(ui.device.image)
        if row is None:
            previous = None
            continue
        if previous and previous[0] == row[0] and math.dist(previous[1], here) < 0.4:
            logger.info(f'T29 pl={spec.id}: at {here}, treasure action {row[0]}, cleared {groups}/{groups}')
            ui.device.click(row[1])
            break
        previous = row[0], here
    else:
        return FAILED

    # One click only. PL11018 showed the green 1/1 for only one captured frame
    # before the quest tracker replaced it. Require both green ticks and a second
    # reading or a clean HUD transition after the verified 0/1 -> 1/1 change.
    completed = False
    for _ in ui.loop(skip_first=False, timeout=8.):
        if ui.appear(POPUP_CONFIRM) or not ui.is_in_main():
            return FAILED
        state = _objectives(ui, spec, groups)
        if completed and (state == (groups, 1) or (state is None and not ui._mg_is_challenge_hud())):
            logger.info(f'T29 pl={spec.id}: treasure counter confirmed 1/1')
            return DONE
        completed = state == (groups, 1)
    return FAILED


def _recheck_guard(ui, spec, guard, groups, deadline):
    """A stalled last approach can still be close enough to watch, never to claim."""
    from tasks.explore.minigames.camps import _close_plate
    from tasks.map.resource.resource import bearing

    previous = None
    for _ in ui.loop(skip_first=False, timeout=5.):
        if (time.monotonic() >= deadline or not ui.is_in_main() or ui.appear(POPUP_CONFIRM)
                or ui.is_mounted() or ui.is_flying()):
            return FAILED
        if ui.field_special_kibo() is not None or ui.field_kibo_plates():
            return SKIP
        fix = ui.minimap.update(ui.device.image, rotation=False)
        here = fix.position
        if (here is None or not fix.local or fix.plane != spec.plane or fix.similarity < .68 or fix.inlier < .42
                or math.dist(here, guard[:2]) > 4.5 or math.dist(here, spec.pos[:2]) > spec.range):
            return FAILED
        state = progress(ui, groups)
        if state not in ((groups - 1, 0), (groups, 0)):
            return FAILED
        if previous is None or previous[0] != state or math.dist(previous[1], here) > .35:
            previous = state, here
            continue
        if (not _nest_path(ui, spec, here, guard) or time.monotonic() >= deadline
                or not ui.nav_flight_clear_of_gates(spec.plane, here, guard[:2])):
            return FAILED
        if ui.field_special_kibo() is not None or ui.field_kibo_plates():
            return SKIP
        logger.info(f'T29 pl={spec.id}: rechecked guard after a short walk stopped at {here}, HUD={state}')
        if _close_plate(ui.device.image):
            # PL20090: a sleeping wild kibo was visible on the right
            # after the 3.67m stop. Look toward the guard once, without
            # advancing or engaging. Recheck protections on fresh frames.
            if _combat(ui) or fix.camera is None or math.dist(here, guard[:2]) < 1.:
                return SKIP
            if not ui.camera_set(bearing(here, guard), threshold=20, trials=2):
                return SKIP
            return 'turned'
        return 'watch'
    return FAILED


def _rock_fix(ui, spec, cleared, deadline, anchor=None):
    """Only use stationary, unambiguous ground fixes on the two levels of PL20320."""
    from tasks.explore.minigames.camps import _close_plate

    mesh = getattr(ui.nav_walk(spec.plane), 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return None
    previous = None
    for _ in ui.loop(skip_first=False, timeout=5.):
        if (time.monotonic() >= deadline or not ui.is_in_main() or ui.appear(POPUP_CONFIRM)
                or ui.is_mounted() or ui.is_flying() or _combat(ui)):
            return None
        fix = ui.minimap.update(ui.device.image, rotation=False)
        here = fix.position
        if (here is None or not fix.local or fix.plane != spec.plane or fix.camera is None
                or fix.similarity < .68 or fix.inlier < .42 or math.dist(here, spec.pos[:2]) > spec.range
                or (anchor is not None and math.dist(here, anchor) > 1.25)):
            return None
        if ui.field_special_kibo() is not None or ui.field_kibo_plates() or _close_plate(ui.device.image):
            return None
        floor = _dry_height(mesh, here)
        if floor is None or progress(ui, 2) != (cleared, 0):
            return None
        if previous is not None and math.dist(previous[0], here) <= .35 and abs(previous[1] - floor) <= .4:
            return here, floor
        previous = here, floor
    return None


def _rock_lookout(ui, spec, prior, deadline):
    """PL20320 lost sight of the flock under the rock. Look back once from the same bank."""
    from tasks.map.resource.resource import bearing

    start = (319.41, -119.07)
    point = (315., -115.)
    if (spec.id != 20320 or spec.plane != 101000 or game_lang() != 'cn'
            or math.dist(prior, (317.82, -118.98)) > 2. or deadline - time.monotonic() < 15.):
        return FAILED
    walk = ui.nav_walk(spec.plane)
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None or mesh.tags is None:
        return FAILED
    height = _dry_height(mesh, point)
    if height is None or abs(height - 245.46) > .75:
        return FAILED

    fix = _rock_fix(ui, spec, 1, deadline, start)
    if fix is None or abs(fix[1] - height) > .8:
        return FAILED
    here = fix[0]
    if math.dist(here, point) > 7. or not ui.nav_flight_clear_of_gates(spec.plane, here, point):
        return FAILED
    line = walk.line(here, point)
    if line.water or line.steep or line.is_blocked:
        return FAILED
    n = math.ceil(line.length / .5)
    for i in range(1, n + 1):
        sample = tuple(a + (b - a) * i / n for a, b in zip(here, point))
        floor = _dry_height(mesh, sample)
        if floor is None or abs(floor - height) > .8:
            return FAILED
    # Both spawners are about five metres above their own floor. The
    # other group's unvisited coordinate is a 63m detour, not evidence
    # that it contains the one missing group. No jump, detour or flight.
    path = mesh.route(here, point, heights=(fix[1], height), radius=.6)
    if (path.status != 'mesh' or not path.points or any(hasattr(q, 'kind') for q in path.points)
            or walk.length(here, path.points) > line.length + .5 or deadline - time.monotonic() < 10.):
        return FAILED
    logger.info(f'T29 pl=20320: 1/2 after losing sight at {here}, look back from {point}')
    if not ui._mg_move_to(spec.plane, (*point, height), threshold=.85, speed='walk', allow_fly=False, timeout=7.):
        return FAILED
    fix = _rock_fix(ui, spec, 1, deadline, point)
    if fix is None or abs(fix[1] - height) > .8:
        return FAILED
    here = fix[0]
    if (math.dist(here, prior) < 1. or time.monotonic() >= deadline
            or not ui.nav_flight_clear_of_gates(spec.plane, here, prior)):
        return FAILED
    return 'watch' if ui.camera_set(bearing(here, prior), threshold=20, trials=2) else FAILED


def _rock_reward_approach(ui, spec, target, deadline):
    """Verify a walk into the upper nest before the normal treasure checks."""
    from tasks.explore.minigames.cage_route import _clear_flight
    from tasks.explore.minigames.camps import _close_plate
    from tasks.map.control.waypoint import Waypoint

    # The egg-free interaction point spans two layers at 244.08m and
    # 264.54m. The lower bank has no directed walk to the upper one.
    fix = _rock_fix(ui, spec, 2, deadline)
    if fix is None:
        # 12-19 14:10:47: 2/2 and no settled fix on the rock; the claim after the clear decides
        return False
    here, height = fix
    plane = spec.plane
    walk = ui.nav_walk(plane)
    point = approach_point(target, _other_interactions(spec, target))[:2]

    def connected(start, y):
        if (abs(y - target[2]) > 1.5 or math.dist(start, point) > 6.
                or not ui.nav_flight_clear_of_gates(plane, start, point)):
            return False
        line = walk.line(start, point)
        if line.is_blocked or line.water or line.steep:
            return False
        route = walk.mesh.route(start, point, heights=(y, target[2]), radius=.65)
        return (route.status == 'mesh' and route.points and not any(hasattr(q, 'kind') for q in route.points)
                and walk.length(start, route.points) <= line.length + .5)

    if not connected(here, height):
        # A single dry triangle west of the nest gives an independent
        # landing check. Never set our height from the reward coordinate.
        pad = (332.5, -115.)
        top = _dry_height(walk.mesh, pad)
        # 12-19 16:44:04: 2/2, the fight had ended at (371.6, -93.39), 45 m from the pad; the claim after the clear
        # decides whenever this approach does not apply
        if (top is None or not connected(pad, top) or not 16. <= top - height <= 24.
                or math.dist(here, pad) > 28. or deadline - time.monotonic() < 15.
                or spec.forbid_mount or spec.forbid_fly or ui.nav_fly_has_stamina is not False
                or plane not in ui._fly_plane_confirmed_set() or not ui.collectible_flight_enabled(plane)
                or not ui.nav_fly_allowed(plane) or ui.nav_gate_at(plane, here)
                or ui._nav_target_has_roof(plane, here, height=height)):
            return False
        ui.nav_height_set(height, here)
        if (not _clear_flight(ui, plane, walk.mesh, here, pad, top)
                or not ui._should_fly_shortcut(here, pad, None, walk=walk, height=top)):
            return False

        def interrupted():
            return (time.monotonic() >= deadline or not ui.is_in_main() or ui.appear(POPUP_CONFIRM)
                    or _combat(ui) or ui.field_special_kibo() is not None
                    or ui.field_kibo_plates() or _close_plate(ui.device.image))

        logger.info(f'T29 pl=20320: 2/2 verified, approach the high nest from {here} via {pad}')
        wp = Waypoint(pad, height=top, threshold=.65, precise=True, timeout=18., expected_end=[interrupted])
        if interrupted() or ui._goto_fly(wp, end=True) != ['arrive']:
            return False
        fix = _rock_fix(ui, spec, 2, deadline, pad)
        if not fix or not connected(*fix):
            return False
        here, height = fix
    ui.nav_height_set(height, here)
    return time.monotonic() < deadline


def _log_missing_hud(ui, spec):
    """
    PL11025 12-16 20:29: no challenge HUD on the bank where it read 0/2 at 18:20, the visit before failed and was
    left by teleport. Log how long ago this challenge's last visit ended, to tell a cooldown from another cause.
    """
    from tasks.map.route.record import RouteRecord

    record = getattr(ui, '_active_route_record', None)
    entry = None
    if isinstance(record, RouteRecord):
        entry = record.entries.get(spec.to_route_target().key)
    if entry and entry.get('time'):
        minutes = (time.time() - entry['time']) / 60
        logger.warning(f'T29 pl={spec.id}: no challenge HUD, route record: last visit {entry.get("status")} '
                       f'{minutes:.0f} min ago ({entry.get("fails", 0)} fails in a row)')
    else:
        logger.warning(f'T29 pl={spec.id}: no challenge HUD, no earlier visit on record')


def peek_bigmap(ui, spec):
    """
    No challenge HUD: look at the challenge's marker on the big map and open its card, where a challenge on cooldown
    or reset may show a timer or another icon. Records both views when the run records frames (ui.capture), logs
    the card's title. Taps only the marker, closes the map whatever opened.

    Pages:
        in: page_main
        out: page_main
    """
    from assets.map.bigmap.asset import BIGMAP_DETAIL_CHECK, BIGMAP_MARK_CHECK
    from module.base.button import ClickButton
    from tasks.map.bigmap.bigmap import BigmapUnavailable

    capture = getattr(ui, 'capture', None)
    here = ui.minimap.position
    try:
        if not ui.bigmap_plane_set(spec.plane):
            return
        prior = ui.bigmap_view_at(spec.plane, here) if here is not None else None
        point = ui.bigmap_goto(spec.pos[:2], prior=prior, allow_zoom_out=False)
        if not isinstance(point, tuple):
            logger.info(f'T29 pl={spec.id}: the big map did not bring the challenge into view')
            return
        if callable(capture):
            capture(f'bigmap_marker_{spec.id}')
        x, y = (int(round(v)) for v in point)
        ui.device.click(ClickButton((x - 2, y - 2, x + 3, y + 3), name='BIGMAP_CHALLENGE'))
        for _ in ui.loop(timeout=3.):
            if ui.appear(BIGMAP_DETAIL_CHECK) or ui.appear(BIGMAP_MARK_CHECK):
                break
        if callable(capture):
            capture(f'bigmap_detail_{spec.id}')
        logger.info(f'T29 pl={spec.id}: big map card at the challenge: {ui.bigmap_title()!r}')
    except BigmapUnavailable as exc:
        logger.info(f'T29 pl={spec.id}: no big map here, {exc}')
    finally:
        ui.ui_goto_main()


def _fight_on(ui, spec=None):
    """
    A fresh screenshot still shows the fight: field combat or a combo with an enemy bar. At the elite bird nests
    (VISIT_SECONDS) field combat or a combo is enough: PL20094 12-19 22:12 hit its Lv.61 bird overhead (combo 88,
    criticals) with the bar at the top of the screen, outside enemy_bars, and the three-bout bound ended the visit.
    """
    ui.device.screenshot()
    engaged = ui.is_field_combat() or ui.is_combo()
    if spec is not None and spec.id in VISIT_SECONDS:
        return bool(engaged)
    return bool(engaged and enemy_bars(ui.device.image))


def _local_guard(ui, spec, here, spawns):
    """A missing group count cannot identify its spawn. Only watch a single nearby, reachable group."""
    nearby = [p for p in spawns if math.dist(here, p[:2]) <= 4.5]
    if len(nearby) != 1 or not ui.nav_flight_clear_of_gates(spec.plane, here, nearby[0][:2]):
        return None
    return nearby[0] if _nest_path(ui, spec, here, nearby[0]) else None


def _watch_local_guard(ui, spec, spawns, fix, cleared, deadline):
    """One stationary recheck after repeated inconclusive encounters. Never select another spawn by elimination."""
    from tasks.combat.field import ENEMY_TOP_BAR_Y, FAR_BAR_HEIGHT
    from tasks.explore.minigames.camps import _close_plate
    from tasks.map.resource.resource import bearing

    anchor = fix.position
    guard = _local_guard(ui, spec, anchor, spawns)
    if guard is None or ui.is_mounted() or ui.is_flying() or time.monotonic() >= deadline:
        return FAILED
    if ui.field_special_kibo() is not None or ui.field_kibo_plates() or _close_plate(ui.device.image):
        return SKIP
    logger.info(f'T29 pl={spec.id}: recheck only the nearby guard at {guard[:2]}, cleared {cleared}/{len(spawns)}')
    if not _combat(ui) and fix.camera is not None and math.dist(guard[:2], anchor) >= 1.:
        ui.camera_set(bearing(anchor, guard), threshold=20, trials=2)
    previous = None
    for _ in ui.loop(skip_first=False, timeout=6.):
        image = ui.device.image
        if (time.monotonic() >= deadline or not ui.is_in_main() or ui.appear(POPUP_CONFIRM)
                or ui.is_flying() or ui.is_mounted() or getattr(image, 'shape', None) != (720, 1280, 3)):
            return FAILED
        now = ui.minimap.update(image, rotation=False)
        if (not now.local or now.plane != spec.plane or now.position is None or now.similarity < .68 or now.inlier < .42
                or math.dist(now.position, spec.pos[:2]) > spec.range or math.dist(now.position, anchor) > .75
                or math.dist(now.position, guard[:2]) > 4.5):
            return FAILED
        if ui.field_special_kibo() is not None or ui.field_kibo_plates() or _close_plate(image):
            return SKIP
        state = progress(ui, len(spawns))
        if state is None or state[1] or state[0] < cleared:
            return FAILED
        advanced = state[0] > cleared
        # A thin, distant bar would send FieldCombat into a pursuit.
        close = any(b.y > ENEMY_TOP_BAR_Y and (b.h > FAR_BAR_HEIGHT or b.y >= 300) for b in enemy_bars(image))
        if not advanced and not ((ui.is_field_combat() or ui.is_combo()) and close):
            previous = None
            continue
        sample = image[120:540:8, 240:1060:8].tobytes()
        if (previous and previous[0] == state and math.dist(previous[1], now.position) <= .35
                and previous[2] != sample):
            if advanced:
                # The outer loop must independently confirm the new count.
                return 'advanced'
            if _local_guard(ui, spec, now.position, spawns) != guard:
                return FAILED
            return 'active'
        previous = state, now.position, sample
    return FAILED


def _team_short(ui, spec):
    """
    Returns:
        str: Why the active squad cannot take the stronghold's guards, '' if it can. Lifts by itself once the squad
            read on 角色 (tasks/combat/squad_record.py) is within SQUAD_MARGIN of their level
    """
    from tasks.combat.squad_record import squad_levels

    guard = GUARD_LEVELS[spec.id]
    levels = squad_levels(ui.config)
    if not levels:
        return f'guards Lv.{guard}, the squad levels were not read on 角色 this week'
    mean = sum(levels) / len(levels)
    if mean + SQUAD_MARGIN < guard:
        return f'guards Lv.{guard}, squad {levels} (mean {mean:.0f})'
    return ''


def _provoke(ui, spec, guards, deadline):
    """Hovering guards of PL11024 / PL20093: one provoked bout at most per call, under stronghold_provoke's checks."""
    if spec.id not in PROVOKE or game_lang() != 'cn' or time.monotonic() >= deadline - 10.:
        return FAILED
    from tasks.explore.minigames.stronghold_provoke import provoke_hovering

    return provoke_hovering(ui, spec, lambda: _objectives(ui, spec, len(guards)), deadline)


def clear_stronghold(ui, spec):
    if spec.type == 29 and game_lang() == 'cn':
        from tasks.explore.minigames.challenge_plates import challenge_gate

        with challenge_gate(ui, spec):
            return _clear_stronghold(ui, spec)
    return _clear_stronghold(ui, spec)


def _clear_stronghold(ui, spec):
    from tasks.combat.field import FIELD_ENGAGE
    from tasks.explore.minigames.camps import _close_plate
    from tasks.explore.minigames.stronghold_edge import guard_bout, guard_destination, upper_approach, upper_arrival
    from tasks.explore.minigames.stronghold_facing import FirstView, on_plateau
    from tasks.explore.minigames.stronghold_glow import GlowWait
    from tasks.map.resource.resource import angle_diff, bearing

    treasure = spec.objects_by_spawner(6040908, 6040909)
    guards = spec.objects_by_tag('monster')
    params = spec.parsed_params()
    if (spec.type != 29 or len(treasure) != 1 or not guards or any(o.spawner != 99010 for o in guards)
            or params.get('challengetag01') != 'puzzle_stronghold_clean'
            or params.get('challengetag02') != 'puzzle_stronghold_chest'):
        return SKIP
    target = spec.object_world_pos(treasure[0])
    if spec.id in GUARD_LEVELS and game_lang() == 'cn':
        short = _team_short(ui, spec)
        if short:
            logger.warning(f'T29 pl={spec.id}: {short}; skipped until the squad is stronger')
            return SKIP
    check_edge = spec.id in (20091, 20093, 20094) and game_lang() == 'cn'
    # PL11021's nest is on a different ledge. Restrict only the guard
    # stage, never a verified 1/1 return to the original treasure.
    ridge = spec.id == 11021 and game_lang() == 'cn'
    if check_edge and not upper_arrival(ui, spec):
        from tasks.explore.minigames.stronghold_edge import SHELF, SITES

        if spec.id not in SHELF:
            return SKIP
        # PL20094 12-19 12:56 and 21:15: the route left her off the upper shelf and the visit was skipped. Onto the
        # shelf, flying where walking does not get there, then check it once more
        shelf = (*SITES[spec.id][0], SHELF[spec.id][0])
        logger.info(f'T29 pl={spec.id}: not on the upper shelf on arrival, onto {shelf[:2]}')
        if not ui._mg_move_to(spec.plane, shelf, threshold=1.5, speed='walk', allow_fly=False, timeout=15.) \
                and not spec.forbid_fly:
            ui._mg_move_to(spec.plane, shelf, threshold=1.5, allow_fly=True, timeout=30.)
        if not upper_arrival(ui, spec):
            return SKIP
    ui._mg_dismount()
    # PL11015: two bars on arrival, then two thin unreadable frames as
    # the birds swooped. This hint can only delay a walk, never start combat.
    observe_until = time.monotonic() + 4. if enemy_bars(ui.device.image) else 0.
    spawns = [spec.object_world_pos(o) for o in guards]
    remaining = spawns.copy()
    seconds = VISIT_SECONDS.get(spec.id, 220.)
    deadline = time.monotonic() + seconds
    previous = None
    missed = 0
    first_miss = None
    approached = False
    watching = None
    turned = False
    rechecked = False
    last_view = None
    lookout = False
    road = False
    reacquired = None
    resumed = False
    lost = Timer(2., count=3)
    # PL20090 progressed after the third short encounter at both 0/3
    # and 1/3. PL20322 spent six encounters at 0/3. PL20320 has its
    # own two-level lookout and a longer first fight.
    # PL20094 12-19 23:12:59: the three-bout bound ended the visit at 0/2 while the hovering bird was still in the
    # fight; the shelf sites' bound came with the old shelf watch, their bouts are the plain fight now
    # PL11021 12-20 13:46:29: the bound's local review ended the visit; its bouts are the plain fight now too
    bounded = (check_edge and spec.id not in (20093, 20094)) or (ridge and spec.id != 11021) or (
        game_lang() == 'cn' and spec.id in (11017, 20090, 20092, 20322))
    high = -1
    bouts = 0
    live = 0
    bank_looks = 0
    bank_fights = 0
    rounds = 0
    walkbacks = 0
    passive_catches = 0
    road_refused = False
    reviewed = False
    local_review = False
    glow = GlowWait() if spec.id in (20090, 20322) and game_lang() == 'cn' else None
    first_view = FirstView.for_site(spec) if game_lang() == 'cn' else None
    paused = 0
    provoked = 0
    swept = 0
    away = None
    for _ in ui.loop(skip_first=False, timeout=seconds):
        if ui.appear(POPUP_CONFIRM):
            return FAILED
        if not ui.is_in_main():
            # PL20091 12-16 22:34:00: an ultimate's dark cut-in at 1/3 read as off the main page and ended the visit.
            # Only a page away for AWAY_SECONDS is
            away = away or time.monotonic()
            if time.monotonic() - away >= AWAY_SECONDS:
                return FAILED
            previous = None
            continue
        away = None
        guard_close = ridge or rechecked or lookout or road or reviewed or local_review
        if (ui.field_special_kibo() is not None or ui.field_kibo_plates()
                or (guard_close and _close_plate(ui.device.image))):
            # PL11020 05:06: two 焰火雀 attacking while the group's own 火花雀 stood by with its plate. Once the
            # objective is confirmed, plates of the group's species are its members (challenge_plates.py).
            gate = getattr(ui, '_mg_plate_gate', None)
            # Before the objective is confirmed only a fight lets the gate judge a plate. Once confirmed it judges
            # every one: PL11020 14:01:04, mid-fight with the bird's bar unread for a frame, the visit was left
            fighting = ui.is_combo() or ui.is_auto_fighting() or enemy_bars(ui.device.image)
            if gate is None or ui.appear(POPUP_CONFIRM):
                return SKIP
            if not gate.confirmed and not fighting:
                # Only the group's own plates in view, before the objective shows: go on without input to them
                if not gate.only_group(ui):
                    return SKIP
                logger.info(f'T29 pl={spec.id}: only the group\'s own plates in view, objective not shown yet')
            elif not gate.confirmed:
                # The heading and the treasure row are templates: a wing over the counter (PL11020 05:06, 0/1 read
                # as 01/1) does not hide that the objective runs
                gate.hud(ui.appear(MG_STRONGHOLD_TREASURE))
            verdict = gate.verdict(ui) if gate.confirmed or fighting else 'clear'
            if paused == 0:
                paused_at = time.monotonic()
            paused = paused + 1 if verdict == 'pause' else 0
            if verdict == 'stop' or paused >= PAUSE_FRAMES and time.monotonic() - paused_at >= PAUSE_SECONDS:
                return SKIP
            if verdict == 'pause':
                previous = None
                continue
        else:
            paused = 0
        if glow is None:
            state = _objectives(ui, spec, len(guards))
            gate = getattr(ui, '_mg_plate_gate', None)
            if gate is not None and state is not None:
                # Two objective reads confirm the challenge for FieldCombat's plate checks too
                gate.hud(True)
        else:
            raw = []
            state = progress(ui, len(guards), spec, raw)
            decision = glow.observe(ui, spec, state, deadline, raw=tuple(raw))
            if decision == 'waiting':
                previous = None
                continue
            if decision in (FAILED, SKIP):
                return decision
        if first_view and not approached and not bouts and not watching:
            decision = first_view.observe(ui, state, deadline)
            if decision in (FAILED, SKIP):
                return decision
            if decision == 'wait':
                previous = None
                continue
        if (rechecked or lookout) and (state is None or state[0] < len(guards) - 1 or time.monotonic() >= deadline
                                      or ui.is_mounted() or ui.is_flying()):
            return FAILED
        if state is None:
            previous = None
            if first_miss is None:
                first_miss = time.monotonic()
            missed += 1
            # At 06:05:42 PL11021 showed the quest tracker on five consecutive
            # frames, then both challenge rows at 4.4 s. At 10:08:17 the old
            # four-frame timeout stopped just 1.9 s into that same transition.
            if missed < 4 or time.monotonic() - first_miss < 5.5:
                continue
            if bounded and (bouts - live >= 3 or reviewed or local_review or road):
                return FAILED
            if not approached and not _combat(ui):
                approached = True
                if not _reenter(ui, spec, target):
                    # PL11021 12-20 15:48:47: HUD unread 12.9 m off the nest, no same-layer path back. Fly to the
                    # nest where the challenge allows it (the ledge and bird nests)
                    if spec.forbid_fly or not (spec.id in VISIT_SECONDS or spec.id in REACH or spec.id == 11021):
                        return FAILED
                    logger.info(f'T29 pl={spec.id}: no walk back into the challenge, flying to the nest')
                    ui._mg_move_to(spec.plane, target, threshold=3., allow_fly=True, timeout=40.)
                missed = 0
                first_miss = None
                continue
            if missed >= 6:
                _log_missing_hud(ui, spec)
                peek_bigmap(ui, spec)
                return FAILED
            continue
        missed = 0
        first_miss = None
        if state != previous:
            previous = state
            continue
        cleared, found = state
        if found:
            return FAILED
        if bounded:
            if cleared < high:
                return FAILED
            if cleared > high:
                high, bouts, live, local_review = cleared, 0, 0, False
        if cleared == len(guards):
            if spec.id == 20320 and game_lang() == 'cn':
                # The rock approach only places the claim; whatever it refuses, claim_cleared decides
                if not _rock_reward_approach(ui, spec, target, deadline):
                    logger.info('T29 pl=20320: rock approach not taken, the claim after the clear')
            return claim_cleared(ui, spec, target, len(guards))
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (fix.position is None or fix.plane != spec.plane or not fix.local
                or fix.similarity < .68 or fix.inlier < .42):
            if lookout:
                return FAILED
            if lost.start().reached():
                return FAILED
            continue
        lost.clear()
        if math.dist(fix.position, spec.pos[:2]) > spec.range:
            return FAILED
        # PL11017 12-20 13:44:51: back at the nest after an out-of-reach spawn, 12 m from the rechecked guard
        if rechecked and math.dist(fix.position, watching[0][:2]) > 12. and spec.id not in REACH:
            return FAILED
        if lookout and math.dist(fix.position, (315., -115.)) > 2.:
            return FAILED
        if bounded and (bouts - live >= 3 or local_review):
            if reviewed or rechecked:
                return FAILED
            reviewed = True
            check = _watch_local_guard(ui, spec, spawns, fix, cleared, deadline)
            if check in (FAILED, SKIP):
                return check
            if check == 'active':
                # End before FieldCombat starts its search walk. Never
                # extend the original encounter or start a new pursuit.
                budget = min(FIELD_ENGAGE - 1., deadline - time.monotonic())
                if budget < 1:
                    return FAILED
                result = guard_bout(ui, spec, timeout=budget)
                if result in FIELD_REFUSED:
                    return SKIP
                if result not in ('win', 'none', 'timeout'):
                    return FAILED
            previous = None
            continue
        engaged = ui.is_field_combat() or ui.is_combo()
        if lookout:
            # A lone bar above the rock can be unrelated. Continue the
            # existing fight only with two local views of active combat
            # and visible bars. Never make another pursuit from here.
            if resumed or time.monotonic() - watching[1] >= 7.:
                logger.info(f'T29 pl=20320: still 1/2 from the lookout at {fix.position}')
                return FAILED
            if not engaged or not enemy_bars(ui.device.image):
                reacquired = None
                continue
            if reacquired is None or math.dist(fix.position, reacquired) > .45:
                reacquired = fix.position
                continue
            resumed = True
        if engaged or enemy_bars(ui.device.image):
            # PL11025 12-16 18:20:36: the group's Lv.47 bird attacked on the upper bank and the old bank recheck
            # refused any fight. Both groups count defeats: the normal bout takes it, with its own protections
            # PL20322 temporarily reached 25.9m from all spawns on the way
            # to 2/3. PL20091 still read 0/3 at 44m and ended 111m from camp.
            nearest = min(math.dist(fix.position, p[:2]) for p in spawns)
            if nearest > 32.:
                if walkbacks >= WALKBACKS:
                    logger.info(f'T29 pl={spec.id}: stop pursuit, nearest guard {nearest:.1f}m away')
                    return FAILED
                # PL20256 12-19 08:31:04: 1/2, the fight drifted 45 m off the spawns. Back to the nearest one
                walkbacks += 1
                back = min(spawns, key=lambda p: math.dist(fix.position, p[:2]))
                logger.info(f'T29 pl={spec.id}: {nearest:.1f}m off the spawns, back to {back[:2]} '
                            f'({walkbacks}/{WALKBACKS})')
                if not ui._mg_move_to(spec.plane, back, threshold=4., speed='run', allow_fly=False, timeout=20.) \
                        and not spec.forbid_fly:
                    ui._mg_move_to(spec.plane, back, threshold=4., allow_fly=True, timeout=40.)
                previous = None
                continue
            budget = deadline - time.monotonic()
            if budget < 1:
                return FAILED
            # Recheck the objective, position and protections between bouts.
            # A lone passing bar can disappear before FieldCombat sees it.
            # End that first look before its 8s search walk can start.
            limit = 24. if engaged else FIELD_ENGAGE - 1.
            if spec.id == 20322 and game_lang() == 'cn' and state == (0, 0) and not engaged and not bouts:
                from tasks.explore.minigames.stronghold_contact import observe_contact

                limit = observe_contact(ui, spec, fix, deadline)
                if limit in (FAILED, SKIP):
                    return limit
            result = guard_bout(ui, spec, timeout=min(budget, limit))
            bouts += 1
            if result == 'timeout' and live < LIVE_BOUTS and _fight_on(ui, spec):
                live += 1
                logger.info(f'T29 pl={spec.id}: the fight is still on after bout {bouts}, live {live}/{LIVE_BOUTS}')
            if (result == 'timeout' and spec.id == 11015 and len(guards) == 1 and game_lang() == 'cn'
                    and not ui.is_in_main()):
                restored = _after_animation(ui, spec, deadline)
                if restored != 'observe':
                    return restored
                previous = None
                continue
            if result in FIELD_REFUSED:
                return SKIP
            if result not in ('win', 'none', 'timeout'):
                return FAILED
            # A field "win" just means no attacker was visible. Remember
            # the last encounter location, never award objective progress.
            if (not lookout and result == 'win' and spec.id == 20320 and state == (1, 0) and watching and turned
                    and len(remaining) == 1 and watching[0] == spawns[1] and game_lang() == 'cn'):
                last_view = fix.position, time.monotonic()
            else:
                last_view = None
            if watching is not None and not turned:
                # PL20320: a "win" just meant the flying guard had
                # left the camera. The two counters still read 0/2, 0/1.
                watching = watching[0], time.monotonic()
            previous = None
            continue
        if last_view is not None and state == (1, 0) and math.dist(fix.position, (319.41, -119.07)) <= 1.25:
            prior, stamp = last_view
            if (time.monotonic() - stamp > 12. or _rock_lookout(ui, spec, prior, deadline) != 'watch'):
                return FAILED
            last_view = previous = None
            lookout = True
            watching = watching[0], time.monotonic()
            continue
        if time.monotonic() < observe_until:
            continue
        if watching is not None:
            guard, arrival = watching
            elapsed = time.monotonic() - arrival
            # PL20094: one bird crossed the camera during the old settle
            # delay, then passed behind us. Observe every frame and take
            # one look around before leaving a quiet spawn.
            if not turned and elapsed >= 2.5 and fix.camera is not None:
                view = bearing(fix.position, guard)
                if math.dist(fix.position, guard[:2]) < 1. or abs(angle_diff(view, fix.camera)) < 45.:
                    view = (fix.camera + 120.) % 360.
                logger.info(f'T29 pl={spec.id}: observe guard at {guard[:2]}, look {view:.0f}°')
                ui.camera_set(view, threshold=20, trials=2)
                watching = guard, time.monotonic()
                turned = True
                previous = None
                continue
            if elapsed < (4.5 if turned else 7.):
                continue
        if road:
            # The west and south spawns are separated by a cliff: never down the wall. 12-20 09:52:12: after the road
            # watch it was still 3/4 and the visit ended; the ordinary next spawn (a mesh walk, never a flight at
            # 11017) decides instead, the road is not watched again
            logger.info(f'T29 pl={spec.id}: road watched, {state}, the next spawn')
            road, road_refused = False, True
            previous = None
            continue
        if (spec.id == 11017 and game_lang() == 'cn' and state in ((2, 0), (3, 0))
                and watching and watching[0] == spawns[0] and len(remaining) == 3
                and spawns[1] in remaining and not rechecked and not reviewed and not road_refused):
            from tasks.explore.minigames.stronghold_road import observe_road_guard

            outcome = observe_road_guard(ui, spec, fix.position, state, deadline)
            if outcome == FAILED:
                # 12-20 04:50:54: at 3/4 the road check stopped before a leg and the visit ended. The ordinary next
                # spawn decides instead; the road is not tried again
                logger.info('T29 pl=11017: road check not taken, the next spawn')
                road_refused = True
                previous = None
                continue
            if outcome != 'watch':
                return outcome
            road = True
            remaining.remove(spawns[1])
            watching, turned, previous = (spawns[1], time.monotonic()), True, None
            continue
        guard = min(remaining, key=lambda pos: math.dist(fix.position, pos[:2]), default=None)
        # A previous visit is not a confirmed kill. PL20090's far
        # remaining coordinate was 35 m across the ridge. Never walk
        # farther than the existing engagement limit to check a guess.
        if guard is None or (bounded and math.dist(fix.position, guard[:2]) > REACH.get(spec.id, 32.)):
            if bounded and watching and bouts and not (rechecked or reviewed):
                local_review = True
                previous = None
                continue
            if (guard is None and spec.id in SWEEP and game_lang() == 'cn' and swept < SWEEPS
                    and cleared < len(guards) and time.monotonic() < deadline - 20.):
                # PL11020 12-15 09:00: 0/1 at the nest, the birds out of view after the spawn was looked at
                from tasks.explore.minigames.stronghold_provoke import sweep_for_group

                swept += 1
                outcome = sweep_for_group(ui, spec, lambda: _objectives(ui, spec, len(guards)), deadline)
                if outcome in ('fought', 'engaged'):
                    remaining = spawns.copy()
                    previous = None
                    continue
                if outcome == FAILED and swept < SWEEPS:
                    # 12-16 22:37:48: after a won bout the birds were out of view for the whole first sweep
                    remaining = spawns.copy()
                    previous = None
                    continue
                return outcome
            if (guard is None and spec.id not in SWEEP and rounds < ROUNDS and 0 < cleared < len(guards)
                    and time.monotonic() < deadline - 20.):
                # PL11017 12-19 08:25 at 3/4 and PL20320 08:34 at 1/2: every spawn looked at once, a group still
                # out. Look at them all once more
                rounds += 1
                logger.info(f'T29 pl={spec.id}: {cleared}/{len(guards)} after every spawn, once more round them')
                remaining = spawns.copy()
                previous = None
                continue
            if (guard is not None and spec.id in REACH and walkbacks < WALKBACKS and ui.is_in_main()
                    and not _combat(ui)):
                # PL11017 12-20 07:42:08: 3/4 with the next spawn out of reach from where the fight had left her. Back
                # to the nest, flying where walking does not get there, then pick again
                walkbacks += 1
                logger.info(f'T29 pl={spec.id}: next spawn {guard[:2]} out of reach from {fix.position}, back to the '
                            f'nest ({walkbacks}/{WALKBACKS})')
                if not ui._mg_move_to(spec.plane, target, threshold=4., speed='run', allow_fly=False, timeout=20.) \
                        and not spec.forbid_fly:
                    ui._mg_move_to(spec.plane, target, threshold=4., allow_fly=True, timeout=40.)
                remaining.append(guard)
                previous = None
                continue
            return FAILED
        # PL20094 12-20 01:14:06: standing on the shelf point, the approach to the lower group (20 m below the
        # shelf) was refused: upper_approach only admits the upper spawn. 20093/20094 fight with the plain bout now
        if ((check_edge and spec.id not in (20093, 20094)) or ridge) and not upper_approach(ui, spec, fix, guard):
            return FAILED
        remaining.remove(guard)
        if (spec.id == 20093 and first_view and guard == first_view.guard
                and (first_view.stationary or on_plateau(fix.position))):
            # Running to a blocked spawn here could replan off the
            # plateau before the field guard can intervene. Only the
            # ordinary objective loop can reacquire a live encounter.
            if first_view.sent is None or math.dist(fix.position, first_view.sent[1]) > .45:
                # PL20093 03:45: the guard birds hovered with full HP and never attacked
                outcome = _provoke(ui, spec, guards, deadline) if provoked < PROVOKE_BOUTS else FAILED
                if outcome != 'fought':
                    return outcome
                provoked += 1
                remaining.append(guard)
                previous = None
                continue
            watching, turned, previous = (guard, time.monotonic()), True, None
            continue
        # PL11025 12-20 04:45:25: 1/2 after the first bank fight. The bank view only holds at 0/0 for the upper
        # spawn; from then on the ordinary approach goes to the remaining group (flying at the bird nests)
        bank = spec.id == 11024 or (spec.id == 11025 and state == (0, 0) and guard == spawns[1])
        if spec.id in (11024, 11025) and game_lang() == 'cn' and bank:
            from tasks.explore.minigames.stronghold_bank import observe_upper_guard

            outcome = observe_upper_guard(ui, spec, fix.position, guard, state, deadline)
            if outcome == FAILED and spec.id == 11025 and bank_looks < BANK_LOOKS:
                # 12-16 18:20:36: the bird engaged while the bank view was checked. 22:47:41: its fire hit the squad
                # (6379/6503) with no bar on screen and a wing over the counter ('141'). Read the objective again: a
                # fight goes to the bout above, else the bank is looked at again
                bank_looks += 1
                logger.info(f'T29 pl=11025: the bank view was interrupted, again ({bank_looks}/{BANK_LOOKS})')
                remaining.append(guard)
                previous = None
                continue
            if outcome == FAILED and spec.id == 11025 and bank_fights < BANK_FIGHTS:
                # 12-20 04:45:26: HUD back after the daily reset, the bird broke three bank views again. It engages on
                # its own: take the guarded plain bout from the bank, then read the objective again
                from tasks.explore.minigames.stronghold_edge import plain_bout

                bank_fights += 1
                logger.info(f'T29 pl=11025: bank views spent, the plain bout from the bank '
                            f'({bank_fights}/{BANK_FIGHTS})')
                # A stale combo must not start FieldCombat's idle search after 8 s
                engaged = ui.is_field_combat() or ui.is_combo()
                fought = plain_bout(ui, spec, 24. if engaged else FIELD_ENGAGE - 1.)
                if fought in FIELD_REFUSED:
                    return SKIP
                # The bank fight is the upper group's bird: once the objective advanced only the lower group is left
                after = _objectives(ui, spec, len(guards))
                if after is None or after[0] == 0:
                    remaining.append(guard)
                previous = None
                continue
            if outcome == FAILED and spec.id == 11024 and provoked < PROVOKE_BOUTS:
                # 12-15 01:00 / 02:22 / 03:02: the island birds hovered with full HP and never attacked
                outcome = _provoke(ui, spec, guards, deadline)
                if outcome == 'fought':
                    provoked += 1
                    remaining.append(guard)
                    previous = None
                    continue
            if outcome != 'watch':
                return outcome
            watching, turned, previous = (guard, time.monotonic()), True, None
            continue
        # PL20090: the next spawn was 35m away across a ridge. Do not
        # convert a nearby observation into another long pursuit.
        # PL11017 12-20 05:57:15: at 3/4 after the recheck the fourth spawn (34 m from the nest) was past 21 m
        if rechecked and (math.dist(fix.position, guard[:2]) > REACH.get(spec.id, 21.)
                          or not _nest_path(ui, spec, fix.position, guard)):
            return FAILED
        turned = False
        point, radius = guard_destination(spec, guard)
        walked = ui._mg_move_to(spec.plane, point, threshold=radius, allow_fly=False, timeout=20.)
        # PL11017 12-20 12:02:32: 3/4 for 200 s, the fourth (south) spawn beyond the cliff that the walk does not cross
        if (not walked and (spec.id in VISIT_SECONDS or spec.id in REACH) and not spec.forbid_fly and ui.is_in_main()
                and not _combat(ui)):
            # PL20094 12-20 04:48:45: at 0/2 the walk to the lower group (20 m below the shelf) failed and the visit
            # ended. At the bird nests the guard is flown to where walking does not get there
            logger.info(f'T29 pl={spec.id}: no walk to the guard at {point[:2]}, flying there')
            walked = ui._mg_move_to(spec.plane, point, threshold=radius, allow_fly=True, timeout=30.)
        if (walked and spec.id == 11017 and game_lang() == 'cn' and cleared == len(guards) - 1
                and passive_catches < PASSIVE_CATCHES and guard != spawns[0] and not _combat(ui)):
            # 12-20: the last group of PL11017 is a passive 24001 group (world_obj_property 2020) that never
            # engages. The coordinator's check: a star-link, the objective read right after
            from tasks.explore.minigames.stronghold_catch import catch_passive_member

            passive_catches += 1
            caught = catch_passive_member(ui, spec, guard, len(guards))
            if caught == SKIP:
                return SKIP
            if caught is not None:
                previous = None
                continue
        if not walked:
            if reviewed or rechecked or not cleared or cleared != len(guards) - 1 or game_lang() != 'cn':
                return FAILED
            outcome = _recheck_guard(ui, spec, guard, len(guards), deadline)
            if outcome in (FAILED, SKIP):
                return outcome
            rechecked = True
            turned = outcome == 'turned'
        watching = guard, time.monotonic()
        previous = None
    # Time up while another kibo stood beside the challenge: it is left alone
    return SKIP if paused else FAILED
