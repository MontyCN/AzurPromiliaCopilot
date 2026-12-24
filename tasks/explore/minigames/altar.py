"""T14 辉印祭坛. Child puzzles repair a pillar, only the parent awards chests."""
from __future__ import annotations

import math
import re
from functools import lru_cache
import time
from collections import Counter
from copy import copy
from dataclasses import replace

import cv2

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import MG_SUBMAP_CHALLENGE_CHECK, MG_SUBMAP_RESTART
from module.base.button import get_button
from module.base.lang import game_lang
from module.base.words import has_word, variants
from module.ocr.ocr import Ocr
from tasks.combat.field import FIELD_REFUSED
from tasks.explore.minigames.data import (
    MinigameSpec,
    minigame_spec,
    solve_t08_tile_walk,
    solve_t09_pillar_toggles,
    solve_t13_monument_square,
)
from tasks.explore.minigames.solvers_extra import (
    T14_PILLAR_HAMILTONIAN,
    T14_PILLAR_HAMILTONIAN_4,
    child_playable_spec,
    parse_t14_child_ids,
)
from tasks.map.world.world import DONE, FAILED, SKIP


class GuardFraction(Ocr):
    """Isolate a small counter from the blue world marker directly behind its denominator."""

    def pre_process(self, image):
        enlarged = cv2.resize(image, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
        return cv2.copyMakeBorder(enlarged, 12, 12, 12, 12, cv2.BORDER_CONSTANT)


OCR_ALTAR_GOALS = Ocr((22, 246, 403, 376), name='OCR_ALTAR_GOALS')
# PL10200: the three CN counters are centred at y=260, 286, 313.
# Exclude the overlapping world distance at y=340 and restart row at 356.
OCR_ALTAR_ROWS_CN = Ocr((15, 244, 258, 330), name='OCR_ALTAR_ROWS_CN')
OCR_ALTAR_DISTANCE = Ocr((919, 194, 1058, 262), name='OCR_ALTAR_DISTANCE')
OCR_ALTAR_GUARD_CN = GuardFraction((195, 280, 229, 294), name='OCR_ALTAR_GUARD_CN')
# 21:02:22 (mg-altar7) PL12063: after all nine pads the child pillar offered 修复图腾 and the counter stayed
# 0/1 until it is pressed; the exact list missed it and the visit gave the challenge up.
REPAIR = ('修复', '修复石柱', '修复图腾')
START_ALTAR = ('调查', '开启玩法', '开启挑战', '开启')
RINGS = ('上层', '中层', '下层')
# CN words. A plain repair is also an individual goal (e.g. PL10209).
# PL10194 uses the same text for both kinds of rotary pillar.
OBJECTIVES = {
    'altar_organ_num': '修复石柱',
    'altar_organ_01': '击败守卫怪物修复石柱',
    'altar_organ_02': '完成祭火之坛修复石柱',
    'altar_organ_03': '完成列序石柱修复石柱',
    'altar_organ_04': '完成巡灵踏板修复石柱',
    'altar_organ_05': '完成遗碑方阵修复石柱',
    'altar_organ_06': '完成列序石柱修复石柱',
}
COUNTER = re.compile(r'(?<!\d)([0-3])[/／]([1-3])(?!\d)')


def fire_child_plan(spec: MinigameSpec):
    """The altar's rules use playable object IDs. In PL10174 ID zero is the totem, not a fire."""
    params = spec.parsed_params()
    parent_id = params.get('parentPlayableId', '')
    if not parent_id.isdigit():
        return None
    parent = minigame_spec(int(parent_id))
    if not parent or parent.type != 14 or spec.id not in parse_t14_child_ids(parent):
        return None
    fires = spec.objects_by_tag('sz')
    indices = {o.idx: i for i, o in enumerate(fires)}
    if not fires or len(indices) != len(fires) or any(o.spawner != 6021523 for o in fires):
        return None
    totems = {o.idx for o in spec.objects_by_spawner(30100)}
    try:
        initial = [int(t) for t in params['defaultActiveIndexStr'].split(',')]
        active = [str(indices[i]) for i in initial if i not in totems]
        rules = []
        for raw in params['mutualExclusionStr'].split('-'):
            src, dst = raw.split(':')
            targets = ','.join(str(indices[int(i)]) for i in dst.split(','))
            rules.append(f'{indices[int(src)]}:{targets}')
    except (ValueError, KeyError):
        return None
    dense = replace(spec, str_param=f'defaultActiveIndexStr#{",".join(active)}|mutualExclusionStr#{"-".join(rules)}',
                    flt_param='', int_param='')
    return solve_t09_pillar_toggles(dense)


def altar_board_plan(child):
    """Map the rectangular 10215 board onto the existing square solver and restore exact tile positions."""
    params = child.parsed_params()
    try:
        width, depth = (float(params[k]) for k in ('ChessboardColumnSize', 'ChessboardRowSize'))
    except (ValueError, KeyError):
        return None
    floor = child.objects_by_spawner(6021490, 6021500)
    if not floor or not (1 <= width <= 5 and 1 <= depth <= 5):
        return None
    origin = floor[0]
    for tile in floor[1:]:
        dx, dz = tile.dx - origin.dx, tile.dz - origin.dz
        length = math.hypot(dx, dz)
        if abs(length - width) < .02:
            ux, uz = dx / length, dz / length
            break
    else:
        return None
    cells = {}
    objects = []
    for obj in [*floor, *child.objects_by_tag('box')]:
        dx, dz = obj.dx - origin.dx, obj.dz - origin.dz
        u, v = (dx * ux + dz * uz) / width, (dz * ux - dx * uz) / depth
        if max(abs(u - round(u)), abs(v - round(v))) > .03:
            return None
        key = round(u) * 3, round(v) * 3
        if obj.tag == 'box':
            if key not in cells:
                return None
        elif key in cells:
            return None
        else:
            cells[key] = child.object_world_pos(obj)
        objects.append(replace(obj, dx=key[0], dz=key[1], dy=0))
    plan = solve_t13_monument_square(replace(child, pos=(0., 0., 0.), objects=tuple(objects)))
    if not plan:
        return None
    for step in plan:
        if step['action'] == 'toggle_za':
            step['pos'] = cells[step['pos'][:2]]
        else:
            source = cells[step['box_pos'][:2]]
            target = cells[step['to_pos'][:2]]
            scale = 1.75 / math.dist(source[:2], target[:2])
            stand = tuple(a + (a - b) * scale for a, b in zip(source, target))
            step.update(box_pos=source, to_pos=target, stand_pos=stand)
    return plan


def _active(ui):
    if ui.appear(MG_SUBMAP_CHALLENGE_CHECK, similarity=.76) or ui.appear(MG_SUBMAP_RESTART, similarity=.78):
        return True
    # 08:08:07-13 (mg-altar7) PL10174: over the bright teal stairs the header scored .73 on every frame and the
    # fire walk ended 'no challenge header'. Its white glyph still matched on all of them (and on no frame
    # outside a challenge).
    image = ui.device.image
    return (getattr(image, 'shape', None) == (720, 1280, 3)
            and bool(get_button(MG_SUBMAP_CHALLENGE_CHECK).match_template_white(image, similarity=.89, threshold=215)))


def _goal_rows(rows, *, goals_known):
    """Pair a detached fraction only with a unique goal on the same baseline."""
    # 12:39 (wave 9) PL10200: '击败守卫怪物修复石柱_0/1' on three of four reads; 07:51 '…石柱-0/1'.
    # Separators the OCR invents between a title and its fraction carry no meaning.
    texts = [(re.sub(r'[_\-·,，、]', '', ''.join((row.ocr_text or '').split())).strip(':：()（）'), row)
             for row in rows]
    labels = {word: title for title in (*OBJECTIVES.values(), '修复残破的石柱') for word in variants(title)}
    # The JP objective has the object before the repair verb, unlike its CN counterpart.
    labels['石柱を修復する'] = '修复石柱'
    for text, row in texts:
        if text in labels:
            if not hasattr(row, 'center'):
                continue
            x, y = row.center
            matches = [frac for frac, other in texts if COUNTER.fullmatch(frac)
                       and hasattr(other, 'center') and other.center[0] > x and abs(other.center[1] - y) <= 8]
            if len(matches) != 1 or sum(t in labels and hasattr(r, 'center') and abs(r.center[1] - y) <= 8
                                        for t, r in texts) != 1:
                continue
            text += matches[0]
        match = COUNTER.search(text)
        if match and match.end() == len(text):
            title = text[:match.start()].rstrip(':：(（')
            if title in labels:
                yield labels[title], int(match[1]), int(match[2]), row
            elif not goals_known and '石柱' in title and has_word(title, '修复') and match[2] == '3':
                yield '修复石柱', int(match[1]), 3, row
        elif goals_known:
            # 12:45 (wave 9) PL10194: at child 10216 the last row read '完成列序石柱修复石柱0' on four frames,
            # its '/1' covered. A named child objective always counts to 1; the numerator alone is enough.
            short = re.fullmatch(r'(.+?)([01])[/／]?', text)
            if (short and short[1] in labels and labels[short[1]] in OBJECTIVES.values()
                    and labels[short[1]] != OBJECTIVES['altar_organ_num']):
                yield labels[short[1]], int(short[2]), 1, row


def repair_progress(rows, goals=()):
    """Return a repair total and any positively identified child indices, independent of HUD order."""
    totals, found = set(), {}
    expected = Counter(goals)
    # PL10194 displays two separate, identically named 0/1 objectives,
    # even though some layouts group matching pillars under a single 0/2.
    split_rotary = game_lang() == 'cn' and goals == (
        OBJECTIVES['altar_organ_01'], OBJECTIVES['altar_organ_03'], OBJECTIVES['altar_organ_06'])
    individual = []
    for title, count, limit, row in _goal_rows(rows, goals_known=bool(goals)):
        if count > limit:
            return None
        if split_rotary and limit == 1 and title in expected:
            individual.append((title, count, getattr(row, 'center', (0, 0))[1]))
        if title in ('修复石柱', '修复残破的石柱') and limit == 3:
            totals.add(count)
        elif title in expected and limit == expected[title]:
            if title in found and found[title] != count:
                return None
            found[title] = count
    if split_rotary and any(title == goals[1] for title, _, _ in individual):
        if Counter(title for title, _, _ in individual) != expected or goals[1] in found:
            return None
        baselines = sorted(y for _, _, y in individual)
        if any(abs(y - centre) > 8 for y, centre in zip(baselines, (260, 287, 313))):
            return None
        found[goals[1]] = sum(n for title, n, _ in individual if title == goals[1])
    if totals and found:
        known = sum(found.values())
        remaining = 3 - sum(expected[title] for title in found)
        if not all(known <= n <= known + remaining for n in totals):
            return None
    done = frozenset()
    if len(goals) == 3 and found.keys() == expected.keys():
        totals.add(sum(found.values()))
        # A combined 1/2 for PL10194 cannot identify which of its pillars is done.
        done = frozenset(i for i, title in enumerate(goals) if found[title] == expected[title])
    return (next(iter(totals)), done) if len(totals) == 1 else None


def repair_goals(spec):
    params = spec.parsed_params()
    return tuple(OBJECTIVES.get(params.get(f'challengetarget{i:02d}')) for i in range(1, 4))


def repaired(rows):
    """Read the aggregate objective alone when the child labels are unknown."""
    result = repair_progress(rows)
    return result[0] if result is not None else None


def _covered_guard_progress(image, rows, goals):
    # PL10199: the 384 m marker covers the second row. Only retry
    # the exact truncated guard label, never infer a repair from it.
    guard = OBJECTIVES['altar_organ_01']
    if goals != (OBJECTIVES['altar_organ_04'], guard, OBJECTIVES['altar_organ_num']):
        return None
    band = [r for r in rows if abs(r.center[1] - 286) <= 8]
    if len(band) != 1 or not 108 <= band[0].center[0] <= 136:
        return None
    if ''.join(band[0].ocr_text.split()) not in (guard + '0', guard + '0!'):
        return None
    fraction = ''.join(OCR_ALTAR_GUARD_CN.ocr_single_line(image).split())
    if fraction != '0/1':
        return None
    corrected = copy(band[0])
    corrected.ocr_text = guard + fraction
    return repair_progress([corrected if r is band[0] else r for r in rows], goals)


def _count(ui, wait=3.0, *, goals=(), completed=None):
    cn_goals = game_lang() == 'cn' and len(goals) == 3 and all(goals)
    individual = cn_goals and len(set(goals)) == 3
    split = cn_goals and goals == (
        OBJECTIVES['altar_organ_01'], OBJECTIVES['altar_organ_03'], OBJECTIVES['altar_organ_06'])
    reader = OCR_ALTAR_ROWS_CN if individual else OCR_ALTAR_GOALS
    previous = None
    covered = 0
    # On a slow stream the entrance animation and one truncated 0/ left
    # just one clean read in three seconds. Still require two matching reads.
    for _ in ui.loop(skip_first=False, timeout=Timer(wait + 2.5, count=4 if cn_goals else 0)):
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
            previous = None
            continue
        # PL10194: a bright wall behind the title gave .67 throughout
        # the round. The white lettering still scored .91 on four frames.
        bright = not _active(ui)
        if bright and not (split and ui.match_white(MG_SUBMAP_CHALLENGE_CHECK, threshold=215, similarity=.89)):
            previous = None
            continue
        rows = reader.detect_and_ocr(ui.device.image)
        if bright and Counter(title for title, _, limit, _ in _goal_rows(rows, goals_known=True)
                              if limit == 1) != Counter(goals):
            previous = None
            continue
        now = repair_progress(rows, goals)
        if individual and now is None:
            now = _covered_guard_progress(ui.device.image, rows, goals)
        if now is None and cn_goals and _fraction_covered(rows):
            # 14:30 / 14:33 (wave 11): the tracked quest's star and distance (1141m, 117m) sat on the
            # fractions of the guard and 列序 rows on every frame (10200, 12062). The marker follows the
            # camera; turn it away once and read again.
            covered += 1
            if covered == 2 and hasattr(ui, 'joystick'):
                ui.joystick.camera_turn(98.)
                previous = None
                continue
        if now is not None and now == previous:
            if completed is not None:
                completed.update(now[1])
            return now[0]
        previous = now
    return None


def _fraction_covered(rows):
    """A goal title read with nothing after it: its fraction is hidden."""
    titles = set(OBJECTIVES.values())
    return any(re.sub(r'\s', '', r.ocr_text or '') in titles for r in rows)


def _pad_flash(image):
    """
    Share of bright cyan particles around the hero's feet. PL12063 14:33 (wave 11): 0.10 / 0.02 / 0.11 on the
    frames right after pads 2-4 lit, 0.001 on the plain board between steps.
    """
    if getattr(image, 'shape', None) != (720, 1280, 3):
        return 0.
    region = image[560:700, 520:760].astype('int16')
    r, g, b = region[..., 0], region[..., 1], region[..., 2]
    return float(((b > 225) & (g > 205) & (r > 140) & (b - r > 40)).mean())


def _quiet_entrance(ui, plates=True):
    """PL10145: nearby wolves hit the player without triggering the auto-combat banner."""
    from tasks.combat.enemy import enemy_bars
    from tasks.explore.minigames.camps import _close_plate

    if not (ui.device.image is not None and ui.is_in_main() and not ui.appear(POPUP_CONFIRM)
            and not ui.is_field_combat() and not ui.is_auto_fighting() and not ui.is_combo()
            and not ui.is_flying() and not ui.is_mounted() and not enemy_bars(ui.device.image)
            and not _close_plate(ui.device.image)):
        return False
    # 10:41 (wave 7b) PL10199: after the turn the 加杜 herd plate (Lv.14) was still in view and the press
    # refused. Opening a pillar attacks nothing (coordinator, as the stacking entries and d50de867): a plain
    # wild plate is logged, a special kibo, an enemy bar or a close plate still stops it.
    if ui.field_special_kibo() is not None:
        return False
    if plates and ui.field_kibo_plates():
        logger.info('T14: passive wild kibo plate in view, interaction only')
    return True


def _without_tracked_marker(rows, entrance=12062, image=None):
    """PL12062: the map pin and its distance are below the right end of the interaction strip."""
    if entrance == 10199 and len(rows) == 2:
        # A tracked destination was far above the single activation
        # row on the lower side of the main pillar. Keep every other row.
        distance, action = sorted(rows, key=lambda row: row.center[1])
        if (action.ocr_text.strip() == '开启' and math.dist(action.center, (808, 364)) <= 6.
                and re.fullmatch(r'[1-9]\d{2,3}m', distance.ocr_text.strip())
                and math.dist(distance.center, (963, 213)) <= 6.):
            return [action]
        # 11:44:49: the far-right edge clipped the final m from 363m.
        # Confirm the complete number with its unit in a second crop.
        if (image is not None and action.ocr_text.strip() == '开启'
                and math.dist(action.center, (808, 364)) <= 6. and math.dist(distance.center, (980, 233)) <= 6.
                and re.fullmatch(r'[1-9]\d{2}', distance.ocr_text.strip())):
            ranges = [r for r in OCR_ALTAR_DISTANCE.detect_and_ocr(image) if 221 <= r.center[1] <= 245]
            if (len(ranges) == 1 and ranges[0].score >= .95 and math.dist(ranges[0].center, (989, 233)) <= 6.
                    and ranges[0].ocr_text.strip() == distance.ocr_text.strip() + 'm'):
                return [action]
    if entrance != 12062:
        return rows
    if len(rows) != 3:
        return rows
    action, pin, distance = sorted(rows, key=lambda row: row.center[1])
    if (action.ocr_text.strip() != '开启' or math.dist(action.center, (808, 364)) > 10
            or pin.ocr_text.strip() != '文' or math.dist(pin.center, (944, 484)) > 6
            or not re.fullmatch(r'[1-9]\d{2,3}m', distance.ocr_text.strip())
            or math.dist(distance.center, (944, 519)) > 6 or abs(pin.center[0] - distance.center[0]) > 4):
        return rows
    return [action]


@lru_cache(maxsize=1)
def _species_names():
    from tasks.kibo.keywords import KiboSpecies

    return frozenset(name for s in KiboSpecies.instances.values() for name in (s.cn, s.jp) if name)


def _without_plates(rows, markers=True):
    """
    PL10200 10:45 (wave 7b): a wandering Lv.23 雾球蛙 put its plate ('Lv.23' over its name, 10-12 px apart)
    into the interaction column on 7 of 8 frames beside a steady 开启 at (808,364). A plate is not an action.
    """
    levels = [r for r in rows if re.match(r'Lv\.?\d', (r.ocr_text or '').strip())]
    names = [r for r in rows if r not in levels and any(
        0 < r.center[1] - lv.center[1] <= 20 and abs(r.center[0] - lv.center[0]) <= 15 for lv in levels)]
    # PL10202 12-21 23:40:41: 火岩灵 without its level beside a steady 开启 on five frames, never pressed.
    names += [r for r in rows if r not in names and (r.ocr_text or '').strip() in _species_names()]
    # PL10199 12:38 (wave 9): the 363m quest distance was clipped to '36' at another place than the two
    # measured ones, beside a steady 开启. Distance labels and one-glyph map icons ('金', '文') are never an
    # action; they are dropped when they stand off the action slot (808,364).
    def marker(r):
        text = (r.ocr_text or '').strip()
        off = math.dist(r.center, (808, 364)) > 24.
        return off and (re.fullmatch(r'\d{1,4}m?\w?', text) is not None or len(text) == 1)

    return [r for r in rows if r not in levels and r not in names and not (markers and marker(r))]


def _press(ui, pos, labels, *, layer=None, entrance=None):
    """Require one exact stable action at a stationary position. Never substitute a different layer."""
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    previous = None
    actions = {word: label for label in labels for word in variants(label)}
    for _ in ui.loop(skip_first=False, timeout=Timer(3.5, count=2 if entrance == 12062 else 0)):
        stamp = time.monotonic() if entrance == 12062 else None
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat():
            return False
        if _active(ui) != (layer is not None or labels == REPAIR):
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if entrance is not None and (fix.plane != 100000 or not fix.local or not _quiet_entrance(ui)):
            return False
        if (fix.position is None or fix.similarity < .68 or fix.inlier < .42
                or math.dist(fix.position, pos[:2]) > 2.8):
            previous = None
            continue
        image = ui.device.image
        detected = OCR_MG_INTERACT.detect_and_ocr(image)
        if entrance is not None and image is not ui.device.image:
            return False
        marker = None
        if labels == START_ALTAR and entrance == 12062 and len(detected) == 2:
            from tasks.explore.minigames.altar_marker import lower_view, same_lower_view

            measured = lower_view(ui, fix, pos, image, detected, stamp)
            if measured is not None:
                action, marker = measured
                detected = [action]
        if labels == START_ALTAR and len(detected) > 1:
            # PL12062 keeps its measured lower-view check for the stairs marker.
            kept = _without_plates(detected, markers=entrance != 12062)
            if entrance == 10199 and len(kept) == 1 < len(detected):
                from tasks.explore.minigames.cage_route import _floor

                # A dropped marker still needs the hero on the pillar's own floor.
                mesh = getattr(ui.nav_walk(fix.plane), 'mesh', None)
                floor = _floor(mesh, fix.position) if mesh is not None and mesh.vertex_y is not None else None
                if floor is None or abs(floor - pos[2]) > 1.:
                    return False
            detected = kept
        if labels == START_ALTAR and entrance in (10199, 12062) and len(detected) != 1:
            from tasks.explore.minigames.cage_route import _floor

            filtered = _without_tracked_marker(detected, entrance, ui.device.image)
            if len(filtered) == 1:
                mesh = getattr(ui.nav_walk(fix.plane), 'mesh', None)
                if mesh is None or mesh.vertex_y is None or mesh.tags is None:
                    return False
                floor = _floor(mesh, fix.position)
                if floor is None or abs(floor - pos[2]) > 1.:
                    return False
                detected = filtered
        if labels == START_ALTAR and len(detected) != 1:
            previous = None
            continue
        rows = [r for r in detected if r.ocr_text.strip() in actions]
        if layer is not None:
            if sorted(actions[r.ocr_text.strip()] for r in rows) != sorted(RINGS):
                previous = None
                continue
            rows = [r for r in rows if actions[r.ocr_text.strip()] == RINGS[layer]]
        if len(rows) != 1:
            previous = None
            continue
        row = rows[0]
        if (entrance == 10200 and (row.ocr_text.strip() != '开启' or not getattr(row, 'score', 0.) >= .94
                                  or math.dist(row.center, (808, 364)) > 8.)):
            return False
        if labels == START_ALTAR and actions[row.ocr_text.strip()] == '开启':
            # PL10200 and PL10199 show just 开启 on the central pillar.
            # Require the sole centred interaction and a close same-plane fix.
            if (not getattr(fix, 'local', False) or math.dist(fix.position, pos[:2]) > 2.2
                    or not 762 <= row.center[0] <= 918 or abs(row.center[1] - 364) > 10):
                previous = None
                continue
        if previous is not None:
            last_pos, last_text, last_centre, last_marker = previous
            if (math.dist(fix.position, last_pos) <= .45 and row.ocr_text == last_text
                    and math.dist(row.center, last_centre) <= 8
                    and ((marker is None and last_marker is None)
                         or (marker is not None and last_marker is not None and same_lower_view(last_marker, marker)))):
                ui.device.click(row.button)
                if layer is None:
                    ui._mg_settle(.85)
                return True
        previous = fix.position, row.ocr_text, row.center, marker
    return False


def _walk(ui, spec, position, radius=2.1):
    if not ui._mg_move_to(spec.plane, position, threshold=radius, allow_fly=not spec.forbid_fly, timeout=28.):
        return False
    ui._mg_dismount()
    if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
        return False
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if fix.position is None or fix.similarity < .68 or fix.inlier < .42:
        return False
    height = ui.nav_height_here(fix.position)
    return (math.dist(fix.position, position[:2]) <= radius + .5
            and (height is None or abs(height - position[2]) <= 3.))


# Ground spots where the main pillar offered 开启 live. PL10194: 12-13 22:04 (274.01, -318.5),
# 12-14 10:32 (274.01, -318.42), 11:25 (274.1, -317.84), 17:39 (274.08, -318.06), all west of the
# plinth. On 12-15 05:21 a flight dropped the hero onto the plinth at (274.89, -317.91), 1.06 m
# from the anchor, and no prompt came in 13 s, before or after facing it.
# PL10202 opened from (209.2, 277.62) on 12-13 22:12 (east, 1.47 m); 12-15 08:17 (wave cl) a flight
# dropped the hero onto the pedestal at (207.33, 277.67), 0.6 m from the anchor, and no row came.
_MAIN_STANDS = {10194: (274.05, -318.2), 10202: (209.2, 277.63)}


def _from_stand(ui, spec, position, labels, entrance):
    """Step to the verified spot, then read the prompt there before any facing pulse."""
    from tasks.map.resource.resource import bearing

    stand = _MAIN_STANDS[spec.id]
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (fix.plane != spec.plane or fix.position is None or not getattr(fix, 'local', False)
            or fix.similarity < .68 or fix.inlier < .42 or math.dist(fix.position, stand) > 4.):
        return False
    # 10:43 (wave 7b): from (276.9,-319.4) east of the plinth the walk stalled, jumped and slid to
    # (273.34,-318.52), .78 m past the stand when the six seconds ran out. Walk once more if needed.
    for _ in range(2):
        if math.dist(fix.position, stand) <= .4:
            break
        ui._mg_move_to(spec.plane, (*stand, position[2]), threshold=.35, speed='walk', allow_fly=False, timeout=6.)
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat() or not _quiet_entrance(ui):
            return False
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (fix.plane != spec.plane or fix.position is None or not getattr(fix, 'local', False)
                or fix.similarity < .68 or fix.inlier < .42):
            return False
    # 14:31 (wave 11): both walks stuck at (272.6,-317.3), 1.5 m short of the 10194 stand and 2.9 m from the
    # anchor. Read from there and let the walk into the plinth below close the rest.
    if math.dist(fix.position, stand) > 1.6 or math.dist(fix.position, position[:2]) > 3.2:
        return False
    if _press(ui, position, labels, entrance=entrance):
        return True
    ui.camera_set(bearing(fix.position, position), threshold=15, trials=2)
    if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat() or not _quiet_entrance(ui):
        return False
    if _press(ui, position, labels, entrance=entrance):
        return True
    # 12-15 07:55:47 (wave cl): at (274.11,-317.97) the hero faced north after the walk back and no
    # prompt came, camera turned or not. All four openings had walked into the plinth towards the
    # anchor and stopped 'stuck at 1.5m', facing it. Do the same, then read again.
    ui._mg_move_to(spec.plane, position, threshold=1.35, speed='walk', allow_fly=False, timeout=4.)
    if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat() or not _quiet_entrance(ui):
        return False
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if (fix.plane != spec.plane or fix.position is None or not getattr(fix, 'local', False)
            or fix.similarity < .68 or fix.inlier < .42 or math.dist(fix.position, stand) > 1.6
            or not 1.2 <= math.dist(fix.position, position[:2]) <= 2.6):
        return False
    return _press(ui, position, labels, entrance=entrance)


def _interact_at_pillar(ui, spec, position, labels):
    """Try the existing row first. Turning away from an altar hides its interaction."""
    from tasks.map.resource.resource import angle_diff, bearing

    if spec.id == 10202 and labels == START_ALTAR and game_lang() == 'cn':
        from tasks.explore.minigames.altar_main_side import open_from_south

        # 10:49 (wave 7b): the south routine refused at (207.9,277.7) and the visit ended there. Only its
        # tap ends the visit; otherwise go on to the verified east stand below.
        if open_from_south(ui, spec, position):
            return True
    entrance = (spec.id if spec.type == 14 and spec.plane == 100000
                and labels == START_ALTAR and game_lang() == 'cn' else None)
    guarded = entrance is not None
    if _press(ui, position, labels, entrance=entrance):
        return True
    # PL10199 05:17 (d15): the 加杜 herd 25 m behind the pillar was in view on arrival. Never press
    # with its plates on screen, but turn towards the pillar first: on 12-14 that view held none.
    if guarded and not _quiet_entrance(ui, plates=False):
        return False
    if entrance in _MAIN_STANDS:
        return _from_stand(ui, spec, position, labels, entrance)
    if not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM) or _active(ui) != (labels == REPAIR):
        return False
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if ((guarded and fix.plane != spec.plane) or fix.position is None or not getattr(fix, 'local', False)
            or fix.similarity < .68 or fix.inlier < .42
            or not .55 <= math.dist(fix.position, position[:2]) <= 2.8):
        return False
    if entrance == 10200:
        from tasks.explore.minigames.altar_entry import face_east_side

        turned = face_east_side(ui, spec, position, fix.position)
        if turned is not None:
            return turned and _press(ui, position, labels, entrance=entrance)
    # world_interact 4120: repair has a three-metre radius and a hero-facing constraint.
    ui.camera_set(bearing(fix.position, position), threshold=15, trials=2)
    if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat():
        return False
    if guarded:
        # A hit during the turn moved us 3.8 m from the pillar. Do not
        # walk through it using the distance measured before the turn.
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (not _quiet_entrance(ui) or _active(ui) or not fix.local or fix.plane != spec.plane
                or fix.position is None or fix.similarity < .68 or fix.inlier < .42
                or not .55 <= math.dist(fix.position, position[:2]) <= 2.8):
            return False
    if math.dist(fix.position, position[:2]) > 1.6:
        ui._mg_move_to(spec.plane, position, threshold=1.35, speed='walk', allow_fly=False, timeout=6.)
    if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat():
        return False
    if guarded and (not _quiet_entrance(ui) or _active(ui)):
        return False
    ui._mg_face_nearby(position)
    if entrance == 10145:
        # The final step left the hero facing 168° and the camera at
        # 30°. Turn the camera only after two quiet, stationary fixes.
        previous = None
        for _ in ui.loop(skip_first=False, timeout=Timer(3., count=2)):
            fix = ui.minimap.update(ui.device.image, rotation=True)
            if (not _quiet_entrance(ui) or _active(ui) or not fix.local or fix.plane != spec.plane
                    or fix.position is None or fix.camera is None or fix.similarity < .68 or fix.inlier < .42
                    or not .55 <= math.dist(fix.position, position[:2]) <= 2.2):
                return False
            aim = bearing(fix.position, position)
            if (previous is not None and math.dist(previous.position, fix.position) <= .35
                    and abs(angle_diff(previous.camera, fix.camera)) < 8.):
                if (abs(angle_diff(aim, fix.camera)) >= 120. and fix.rotation is not None
                        and abs(angle_diff(aim, fix.rotation)) < 25.):
                    ui.camera_set(aim, threshold=15, trials=2)
                break
            previous = fix
        else:
            return False
    return _press(ui, position, labels, entrance=entrance)


def _entrance_fight(ui, spec, origin):
    """PL10145: the Lv.9 伶牙狼 pack at the pillar attacks on arrival (12-13 22:07, 12-14 10:33).
    Answer only enemies that already fight, as the guard objective does, then walk back."""
    from tasks.combat.enemy import enemy_bars

    if spec.type != 14 or spec.plane != 100000 or game_lang() != 'cn':
        return False
    # The bars come and go as the wolves circle: 10:33 showed none on arrival, one bar 2 s later.
    for _ in ui.loop(skip_first=False, timeout=Timer(2.5, count=4)):
        if (not ui.is_in_main() or _active(ui) or ui.field_special_kibo() is not None
                or ui.appear(POPUP_CONFIRM)):
            return False
        if enemy_bars(ui.device.image) or ui.is_field_combat() or ui.is_auto_fighting() or ui.is_combo():
            break
    else:
        return False
    logger.info(f'T14 pl={spec.id}: enemies fight at the entrance, answering them first')
    if ui.field_fight(timeout=90, provoke=False, shiny_action='abort') != 'win':
        return False
    return _walk(ui, spec, origin, 2.2)


def _open_rings(ui, spec, pos):
    """
    PL10203 07:58 (wave cl): beside the rotary pillar the column held 调查 above two 月麻 gather rows and no
    ring control; the ring turns only appear after the pillar is investigated (as on PL10210). Tap the sole
    调查 row read twice at the same place, then wait for all three rings. Gather rows are never touched.
    """
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    previous = None
    pressed = False
    for _ in ui.loop(skip_first=False, timeout=Timer(8., count=6)):
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat() or not _active(ui):
            return False
        rows = OCR_MG_INTERACT.detect_and_ocr(ui.device.image)
        texts = [(r.ocr_text or '').strip() for r in rows]
        if set(RINGS) <= set(texts):
            return True
        if pressed:
            continue
        fix = ui.minimap.update(ui.device.image, rotation=False)
        looks = [r for r, t in zip(rows, texts) if t == '调查']
        if (len(looks) != 1 or fix.position is None or fix.similarity < .68 or fix.inlier < .42
                or math.dist(fix.position, pos[:2]) > 2.8):
            previous = None
            continue
        row = looks[0]
        if previous is not None and math.dist(previous, row.center) <= 6.:
            logger.info(f'T14 pl={spec.id}: investigating the rotary pillar before its rings')
            ui.device.click(row.button)
            pressed = True
            continue
        previous = row.center
    return False


def _investigate(ui, spec, pos, word='调查'):
    """Tap the sole `word` row (调查) read twice at the same place beside `pos`. Other rows are never touched."""
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(4., count=4)):
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat() or not _active(ui):
            return False
        rows = OCR_MG_INTERACT.detect_and_ocr(ui.device.image)
        looks = [r for r in rows if (r.ocr_text or '').strip() == word]
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (len(looks) != 1 or fix.position is None or fix.similarity < .68 or fix.inlier < .42
                or math.dist(fix.position, pos[:2]) > 2.8):
            previous = None
            continue
        row = looks[0]
        if previous is not None and math.dist(previous, row.center) <= 6.:
            logger.info(f'T14 pl={spec.id}: {word} at the pillar from {fix.position}')
            ui.device.click(row.button)
            ui._mg_settle(.85)
            return True
        previous = row.center
    return False


def _investigate_round(ui, child, sign, word='调查'):
    """
    08:10 (mg-altar7) PL10216: from (247.72,-313.69), west of the sign, no 调查 came before or after facing it;
    at 05:55 it came from (249.64,-314.96), east. Try the far side, then the two flanks, 1.2 m out.
    """
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if fix.position is None:
        return False
    away = math.atan2(fix.position[0] - sign[0], fix.position[1] - sign[1])
    for turn in (math.pi, math.pi / 2, -math.pi / 2):
        angle = away + turn
        stand = (sign[0] + 1.2 * math.sin(angle), sign[1] + 1.2 * math.cos(angle), sign[2])
        logger.info(f'T14 pl={child.id}: trying the guard pillar from {stand[:2]}')
        ui._mg_move_to(child.plane, stand, threshold=.5, allow_fly=False, timeout=8.)
        ui._mg_face_nearby(sign)
        if _investigate(ui, child, sign, word):
            return True
    return False


def _guard_in_view(ui):
    """Turn the camera a quarter at a time; True as soon as an enemy bar shows."""
    from tasks.combat.enemy import enemy_bars

    for _ in range(4):
        if enemy_bars(ui.device.image) or ui.is_field_combat():
            return True
        ui.joystick.camera_turn(126.)
        ui._mg_settle(.5)
        ui.device.screenshot()
    return bool(enemy_bars(ui.device.image))


def _guard_child(ui, child, before, goals):
    """
    击败守卫怪物 (PL10216 of 10194, PL10213 of 10202): the child is a sign pillar (spawner 30100) and two guard
    groups (99010) a few metres off. 20:59-21:00 (mg-altar7): a flight landed 2.1 m from the 10216 sign and the
    bespoke stance check (camera 263±10, 0.4 m of one measured spot) waited out its 9 s and gave the challenge
    up. Walk to the sign, face it, 调查 it once, then go to each guard spot and fight what is there; the
    caller then reads the parent counter and presses the pillar's repair row. Special kibo abort the fight
    (field_fight); plain plates are not attacked.
    """
    from tasks.map.resource.resource import bearing

    signs = child.objects_by_spawner(30100)
    groups = [child.object_world_pos(o) for o in child.objects_by_spawner(99010)]
    if len(signs) != 1:
        return SKIP
    sign = child.object_world_pos(signs[0])
    # 23:32:34 (mg-altar7): the walk to 1.4 m stuck at 1.6 m against the pillar; reading from there is fine.
    _walk(ui, child, sign, radius=1.4)
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if fix.position is None or math.dist(fix.position, sign[:2]) > 2.8:
        return FAILED
    ui._mg_face_nearby(sign)
    if not _investigate(ui, child, sign):
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if fix.position is not None:
            ui.camera_set(bearing(fix.position, sign), threshold=15, trials=2)
        if not _investigate_round(ui, child, sign):
            # The guards may already be out (a retry after a lost fight): the fights below still apply.
            logger.info(f'T14 pl={child.id}: no 调查 at the guard pillar, looking for the guards')
    # 05:55 (mg-altar7) PL10216: the 调查 woke two Lv.13 厄卒 by the sign and a wolf; the fight at the first spot
    # ended 'win' on "nothing left on screen" while a guard stood behind the camera, the counter stayed 0/1, and
    # the walk to the second spot (a ledge 3 m up) fell off the shelf. Fight where the guards come; when the
    # screen is empty, look round in four quarter turns before walking to a spot.
    spots = sorted(groups, key=lambda g: math.dist(g[:2], sign[:2]))
    walks = wakes = 0
    deadline = time.monotonic() + 240.
    while time.monotonic() < deadline:
        if _count(ui, wait=1.5, goals=goals) == before + 1:
            return DONE
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
            return FAILED
        if ui.field_special_kibo() is not None:
            return SKIP
        result = ui.field_fight(timeout=90, provoke=True, shiny_action='abort')
        logger.info(f'T14 pl={child.id}: guard fight {result}')
        if result in FIELD_REFUSED:
            return SKIP
        if result not in ('win', 'none'):
            return FAILED
        if _guard_in_view(ui):
            continue
        # 10:07:59 (mg-altar7) PL12064: once the guards are down the sign offers 调查 again, and that tap is the
        # repair (击败守卫怪物 1/1 at once). 10:15:50 PL10216: the walk back stopped on top of the sign slab and no
        # row came; read from the sides as on arrival. Up to three times (a reset guard wakes again).
        if wakes < 3:
            _walk(ui, child, sign, radius=1.4)
            ui._mg_face_nearby(sign)
            if _investigate(ui, child, sign) or _investigate_round(ui, child, sign):
                wakes += 1
                logger.info(f'T14 pl={child.id}: 调查 at the guard pillar again ({wakes})')
                continue
        if walks >= len(spots):
            break
        spot = spots[walks]
        walks += 1
        logger.info(f'T14 pl={child.id}: no guard in view, walking to the guard spot {spot[:2]}')
        ui._mg_move_to(child.plane, spot, threshold=3., allow_fly=False, timeout=12.)
    # As on the pad board (修复图腾 after the ninth pad), the pillar's own repair row follows; the caller
    # reads the counter and presses it.
    return DONE


def _rings_round(ui, spec, pos):
    """Read the rotary pillar from its far side and flanks, 1.3 m out (as the guard sign)."""
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if fix.position is None:
        return False
    away = math.atan2(fix.position[0] - pos[0], fix.position[1] - pos[1])
    for turn in (math.pi, math.pi / 2, -math.pi / 2):
        angle = away + turn
        stand = (pos[0] + 1.3 * math.sin(angle), pos[1] + 1.3 * math.cos(angle), pos[2])
        logger.info(f'T14 pl={spec.id}: trying the rotary pillar from {stand[:2]}')
        ui._mg_move_to(spec.plane, stand, threshold=.5, allow_fly=False, timeout=8.)
        ui._mg_face_nearby(pos)
        if _open_rings(ui, spec, pos):
            return True
    return False


def _rotary(ui, spec, pos, before, goals=(), path=T14_PILLAR_HAMILTONIAN):
    """Without a live response to a turn, never continue through the remaining combinations."""
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    if not _walk(ui, spec, pos):
        return FAILED
    # PL10210 08:15 (wave cl): the bespoke check wanted an outlined pillar and a lone row, but 灌木 sat under
    # 调查 and the outline was not found; the same generic investigation as PL10203 applies.
    if not (_open_rings(ui, spec, pos) or _rings_round(ui, spec, pos)):
        # 13:49:50 / 15:06 (mg-altar7) PL10217: after the first pillar locked, the second offered neither 调查 nor
        # rings. Let the caller go on to the child's sign instead of giving the challenge up.
        return 'unopened'
    for layer in path:
        if not _press(ui, pos, RINGS, layer=layer):
            return FAILED
        # Either the controls leave and come back, or (PL10210 10:47 wave 7b) they stay while the layer
        # turns: its glyph changed between frames 5849097238 and 5849098167 with the rows in place. Give the
        # turn 1.2 s, then read the parent's counter before the next layer.
        absent, away, gone = 0, False, Timer(.6, count=1)
        turned = Timer(1.2).start()
        # 12:43 (wave 9) PL10203: the 21st turn ran out of this window while two counter reads (up to
        # 1.5 s each) were taken; give the turn and its reads eight seconds.
        for _ in ui.loop(skip_first=False, timeout=Timer(8.)):
            if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or not _active(ui):
                return FAILED
            labels = {r.ocr_text.strip() for r in OCR_MG_INTERACT.detect_and_ocr(ui.device.image)}
            if not labels.intersection(RINGS):
                absent += 1
                away = away or gone.start().reached()
                if away and _count(ui, wait=1.5, goals=goals) == before + 1:
                    return DONE
            elif labels.issuperset(RINGS) and (away or turned.reached()):
                if not away and _count(ui, wait=1.5, goals=goals) == before + 1:
                    return DONE
                break
            else:
                absent = 0
                gone.clear()
        else:
            # 14:37 / 14:40 (wave 11): after the 21st turn on 10203 and the 7th on 10210 the ring controls
            # left and never came back while the objective stayed 0/1. The pillar has locked at its answer;
            # the objective waits for the other pillar.
            return 'locked' if absent >= 3 else FAILED
    return 'exhausted'


def _child(ui, child, before, goals=()):
    """Run the child interaction, leaving repair and its verification to the parent."""
    if child.objects_by_spawner(6021523):
        return ui.solve_t09_spirit_steps(child)
    if child.objects_by_spawner(6040720):
        from tasks.explore.minigames.tiles import TileWalk

        class AltarTiles(TileWalk):
            """
            PL10199 07:54 (wave cl): inside the altar the HUD lists the parent's three goals and no tile
            counter. The counter crop read '0/1' of 完成巡灵踏板修复石柱 under the lit first tile, so the walk
            stopped at 'unconfirmed tile 1/9'. Here two settled fixes on each tile decide the step, and the
            parent's own goal row confirms the whole board afterwards.
            """

            def _count(self):
                self._hud = False
                return None

            def _pulse(self, heading, seconds, *, hop=False):
                # 14:33 (wave 11) PL12063: after the 0.41 s centring pulse on pad 1 the hero coasted 0.75 m on,
                # 0.53 m from pad 2, before the next step. A coast onto the next pad is an extra step that resets
                # the board. Keep strides short so fresh fixes steer each pad.
                super()._pulse(heading, min(seconds, .9 if seconds > .5 else seconds * .75), hop=hop)

            def _progress(self, visited, path, final):
                # Per-step confirmation without a counter: the pad's blue flash under the hero within ~1 s.
                flash = 0.
                fix = None
                for _ in self.ui.loop(skip_first=False, timeout=Timer(1.2, count=3)):
                    flash = max(flash, _pad_flash(self.ui.device.image))
                    fix = self.ui.minimap.update(self.ui.device.image, rotation=False)
                if (fix is None or fix.position is None or fix.similarity < .68 or fix.inlier < .42
                        or not getattr(fix, 'local', True)):
                    return False
                self._last_fix = fix
                pad = visited[-1]
                rest = [p for p in path if p not in visited]
                nearer = [p for p in rest if math.dist(fix.position, p[:2]) < math.dist(fix.position, pad[:2])]
                logger.info(f'T08 pl={self.spec.id}: pad {len(visited)}/{len(path)} flash {flash:.3f}'
                            + (', coasted towards an unlit pad' if nearer else ''))
                return math.dist(fix.position, pad[:2]) <= .9

        path = solve_t08_tile_walk(child)
        if not path:
            return FAILED
        # The child has no reward object. Reuse the walk without the chest stage,
        # and never press the parent restart button while on a child.
        board = AltarTiles(ui, replace(child, can_restart=False))
        # 14:28 (wave 11) PL10133: the walk to the entry stage stuck 4.0 m short after its one jump and the
        # board was never started. Walk there up to twice before the board walk takes over.
        from tasks.explore.minigames.tiles import entry_approach

        stage = entry_approach(path, child.plane)
        if stage:
            for _ in range(2):
                if ui._mg_move_to(child.plane, stage, threshold=.75, allow_fly=False, speed='walk', timeout=12):
                    break
        return DONE if board.walk(path) else FAILED
    if child.objects_by_spawner(6021490):
        from tasks.explore.minigames.monument import MonumentSquare

        plan = altar_board_plan(child)
        if not plan:
            return SKIP

        class AltarBoard(MonumentSquare):
            def _reward(self):
                # The last verified slide merely permits checking the repair. No local chest.
                return DONE

        return AltarBoard(ui, child).run(plan)
    if child.objects_by_spawner(99010):
        if ui.field_special_kibo() is not None:
            return SKIP
        return _guard_child(ui, child, before, goals)
    # Both spawners use blueprint 300088 and altar_organ_03/06 (列序石柱).
    # Never attack them or cast an unrelated Kibo puzzle ability.
    pillars = child.objects_by_spawner(6021530, 6040900)
    if pillars:
        # Stop on the first unverified action. Two nearby pillars can belong to the same
        # objective. Only the parent's confirmed count establishes an advance.
        # 12:43 (wave 9): the child has two rotary pillars of one 列序 objective. When every state of the
        # nearer one leaves the counter unchanged, the other is turned through its own states.
        for obj in sorted(pillars, key=lambda p: math.hypot(p.dx, p.dz)):
            path = T14_PILLAR_HAMILTONIAN_4 if obj.spawner == 6040900 else T14_PILLAR_HAMILTONIAN
            result = _rotary(ui, child, child.object_world_pos(obj), before, goals if game_lang() == 'cn' else (),
                             path=path)
            if result not in ('exhausted', 'locked', 'unopened'):
                return result
            logger.info(f'T14 pl={child.id}: rotary pillar at {child.object_world_pos(obj)[:2]} {result}')
        if _count(ui, wait=1.5, goals=goals) == before + 1:
            return DONE
        # 10:10 / 10:12 (mg-altar7) PL12065: both 列序 pillars locked after 19 turns each and the objective stayed
        # 0/1. As the guard sign after its fight (调查 there was the repair), try the child's own sign.
        signs = child.objects_by_spawner(30100)
        if len(signs) == 1:
            sign = child.object_world_pos(signs[0])
            _walk(ui, child, sign, radius=1.4)
            ui._mg_face_nearby(sign)
            if _investigate(ui, child, sign) or _investigate_round(ui, child, sign):
                logger.info(f'T14 pl={child.id}: 调查 at the sign after the rotary pillars locked')
        return DONE
    return SKIP


def altar(ui, spec: MinigameSpec):
    """Activate the parent, resolve each objective, and require three verified repairs before claiming."""
    from tasks.explore.minigames.rewards import collect_result, remember_gold

    ids = parse_t14_child_ids(spec)
    main = spec.objects_by_tag('main')
    if len(set(ids)) != 3 or len(main) != 1 or main[0].spawner != 6021620:
        return SKIP
    children = [child_playable_spec(spec, cid) for cid in ids]
    for cid, child in zip(ids, children):
        if (child is None or child.type != 39 or child.id != cid or len(child.objects_by_spawner(30100)) != 1
                or child.parsed_params().get('parentPlayableId', str(spec.id)) != str(spec.id)):
            return SKIP
    origin = spec.object_world_pos(main[0])
    approach = None
    if spec.id in (12062, 10200) and game_lang() == 'cn':
        from tasks.explore.minigames.altar_entry import approach_main

        approach = approach_main(ui, spec, origin)
    # 23:33:43 (mg-altar7) PL10200: the measured approach stopped .82 m from its spot, 1.53 m from the pillar,
    # and the visit ended there. A refused approach falls back to the ordinary walk and the prompt read.
    if not approach and not _walk(ui, spec, origin, 2.2):
        return FAILED
    entered = not _active(ui)
    if entered:
        opened = _interact_at_pillar(ui, spec, origin, START_ALTAR)
        # 10:42 (wave 7b): the pack circled behind the pillar, the fight saw nothing for 5 s and ended 'win',
        # and the wolves bit again before the second press. Answer up to three waves.
        for _ in range(3):
            if opened or not _entrance_fight(ui, spec, origin):
                break
            opened = _interact_at_pillar(ui, spec, origin, START_ALTAR)
        if not opened and ui._has_nav_context():
            from tasks.explore.minigames.prompt import open_prompt

            opened = open_prompt(ui, spec, origin, ('开启',), radius=1.5)
            if opened:
                ui._mg_settle(.85)
        if not opened:
            return FAILED
        if not ui.is_in_main():
            ui._mg_dismiss_intro(start_drawer=True)
    goals = repair_goals(spec)
    completed = set()
    count = _count(ui, goals=goals, completed=completed)
    if count is None and entered:
        # 05:53 / 05:59 (mg-altar7): 12062 and 10200 both opened, then the goal rows read once or with the
        # tracked quest's distance on them ('…修复石柱07136'). A challenge this visit opened starts at 0/3.
        logger.info(f'T14 pl={spec.id}: count unreadable right after opening, a fresh challenge is 0/3')
        count = 0
    if count is None:
        logger.info(f'T14 pl={spec.id}: parent repair count unavailable')
        return FAILED
    def _reenter_on_foot(child, pillar):
        """
        21:13:04-21:13:59 (mg-altar8) PL10218, 205 m from the 10194 parent: the 50 s flight (an orbit at the end)
        arrived with the challenge gone (quest tracker back on the HUD), and the pillars offered nothing. Repairs are
        kept by the game (12062 and 10145 reopened at their counts), so go back, open it again and walk the leg on
        the nav mesh this time.
        """
        logger.info(f'T14 pl={spec.id}: the challenge ended on the way to {child.id}, reopening and walking')
        if not _walk(ui, spec, origin, 2.2) or not _interact_at_pillar(ui, spec, origin, START_ALTAR):
            return False
        if not ui.is_in_main():
            ui._mg_dismiss_intro(start_drawer=True)
        if not ui._mg_move_to(child.plane, pillar, threshold=2.5, allow_fly=False, timeout=240.):
            return False
        return _active(ui)

    def repair(child, before):
        """One child pillar from `before` to `before + 1`: DONE, or FAILED/SKIP."""
        pillar = child.object_world_pos(child.objects_by_spawner(30100)[0])
        logger.info(f'T14 pl={spec.id}: child {child.id} at {pillar}, {before}/3')
        # 12:27:35 (mg-altar7) PL10212: the flight dropped onto an overhead roof (173.5 m vs 108.1 m) and the
        # visit ended at 2/3. A second walk takes off from where the first one stopped.
        if not (_walk(ui, child, pillar, 2.5) or _walk(ui, child, pillar, 2.5)):
            return FAILED
        if not _active(ui) and not _reenter_on_foot(child, pillar):
            return FAILED
        # An unreadable counter (quest marker over it) is no evidence of a different count.
        if _count(ui, goals=goals) not in (before, None):
            return FAILED
        # A bare pillar has no puzzle in the data. Use its own verified repair prompt.
        # A 0/1 fire objective says nothing about the six individual
        # toggles. On re-entry only an already available repair is safe.
        resume_fire = (child.id == 10174 and spec.id == 10200 and game_lang() == 'cn'
                       and ui._has_nav_context() and (not entered or before != 0))
        if resume_fire:
            logger.info('T14 pl=10200: fire state unknown on resume, checking only for repair')
            if not _press(ui, pillar, REPAIR) or _count(ui, wait=5., goals=goals) != before + 1:
                return FAILED
            return DONE
        if len(child.objects) > 1:
            result = _child(ui, child, before, goals)
            if result != DONE:
                return SKIP if result == SKIP else FAILED
            current = _count(ui, goals=goals)
            if current == before + 1:
                return DONE
            if current not in (before, None):
                return FAILED
            if not _walk(ui, child, pillar, 2.5):
                return FAILED
        # The repair tap is the action; an unreadable counter after it is not a refusal (a wrong
        # count still stops the visit).
        # 12:20:32 / 12:27 (mg-altar7) PL10205, PL10212: the bare 修复石柱 child offered 调查, not 修复, and
        # the visit gave up at 2/3. The guard and rotary signs repaired on 调查 too.
        repaired = (_interact_at_pillar(ui, child, pillar, REPAIR) or _investigate(ui, child, pillar)
                    or _investigate_round(ui, child, pillar))
        if not repaired or _count(ui, wait=5., goals=goals) not in (before + 1, None):
            return FAILED
        return DONE

    if count in (1, 2) and len(completed) != count:
        # The game permits free choice of which pillar to repair. Never assume a partial
        # count means the first N children in asset order have been solved.
        twins = [i for i, g in enumerate(goals) if Counter(goals)[g] > 1]
        if not twins or not all(i in twins for i in range(3) if i not in completed):
            logger.info(f'T14 pl={spec.id}: {count}/3 repairs, child identities not confirmed')
            return FAILED
        # 17:19:29 (mg-altar7) PL10194: 2/3 with two identically named 列序 goals, so the HUD cannot say which
        # rotary child is left. Try the unconfirmed ones, the later first (sweeps run them in order); one that is
        # already repaired leaves the counter as it was and the next is tried.
        for child in reversed([c for i, c in enumerate(children) if i not in completed]):
            now = _count(ui, goals=goals)
            if now == 3:
                break
            before = count if now is None else now
            result = repair(child, before)
            if result == SKIP:
                return SKIP
            if result == DONE:
                count = before + 1
            else:
                logger.info(f'T14 pl={spec.id}: child {child.id} gave no repair, trying the other twin')
        if _count(ui, goals=goals) not in (3, None):
            return FAILED
    elif count < 3:
        pending = [child for index, child in enumerate(children) if index not in completed]
        for before, child in enumerate(pending, start=count):
            result = repair(child, before)
            if result != DONE:
                return result
    # 12:09:34 (mg-altar7) PL12062: all three goals 1/1, the flight back dropped below the terrace and the
    # challenge, still up, was abandoned; 13:39:04 PL10145 / 13:43 PL10201: at the parent pillar the only row
    # was 获取, the challenge's own finish. 14:57 PL10145: a reopened challenge kept 3/3 and went straight to the
    # chests. Walk on foot if needed and tap 获取 while the challenge is up; only then is gold earned.
    if not _walk(ui, spec, origin, 2.2):
        ui._mg_move_to(spec.plane, origin, threshold=1.8, allow_fly=False, speed='walk', timeout=25.)
    if _active(ui):
        ui._mg_face_nearby(origin)
        if not (_investigate(ui, spec, origin, '获取') or _investigate_round(ui, spec, origin, '获取')):
            logger.warning(f'T14 pl={spec.id}: all three repaired, no 获取 at the parent pillar')
            return FAILED
        logger.info(f'T14 pl={spec.id}: 获取 at the parent pillar')
        # 16:08:15 (mg-altar7) PL10145: the restoration beam played for seconds after 获取 with the header still up;
        # the claim looked a second later, found no chest and the challenge was abandoned mid-animation. Wait for
        # the header to leave (two reads) before the claim.
        gone = Timer(1., count=1)
        for _ in ui.loop(skip_first=True, timeout=Timer(25., count=10)):
            if ui.is_in_main() and not ui.appear(POPUP_CONFIRM):
                if _active(ui):
                    gone.clear()
                elif gone.start().reached():
                    break
        else:
            logger.warning(f'T14 pl={spec.id}: the challenge header stayed 25 s after 获取')
            return FAILED
        logger.info(f'T14 pl={spec.id}: challenge finished after 获取')
        remember_gold(ui, spec, finished=True)
    remember_gold(ui, spec)
    result = collect_result(ui, spec, gold=True)
    if result != DONE and _chests_gone(ui, spec):
        return DONE
    return result


def _chests_gone(ui, spec):
    """
    12-16 19:26 PL10145 and 17:15 PL12062: after the finish all three reward chests stood within reach of the gold
    spot; three taps opened them, but the tier claim credited two (the first tap's row count was read mid-animation),
    and the challenge already counted on the panel. With the finish seen (or chests already opened on the record)
    and no 宝箱 row left at the cluster, the rewards are taken.
    """
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    record = getattr(ui, '_active_route_record', None)
    entry = getattr(record, 'entries', {}).get(spec.to_route_target().key, {}) if record is not None else {}
    rewards = entry.get('rewards', {})
    if not (rewards.get('finished') or rewards.get('opened')) or not ui.is_in_main():
        return False
    chests = [spec.object_world_pos(o) for o in spec.objects_by_tag('chest_2', 'chest_1', 'chest_0')]
    if len(chests) != 3:
        return False
    centre = tuple(sum(c[i] for c in chests) / 3 for i in range(3))
    ui._mg_move_to(spec.plane, centre, threshold=1.0, allow_fly=False, speed='walk', timeout=10.)
    taps = 0
    # The rows come up a moment after the character stands
    empty = Timer(1., count=1)
    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(8., count=6)):
        if not ui.is_in_main() or getattr(ui.device.image, 'shape', None) != (720, 1280, 3):
            return False
        # Only a read from the cluster centre can say "none left" (a far read sees no row either).
        fix = ui.minimap.update(ui.device.image, rotation=False)
        if (fix.position is None or fix.similarity < .68 or fix.inlier < .42
                or math.dist(fix.position, centre[:2]) > 1.5):
            empty.clear()
            previous = None
            continue
        chests = [r for r in OCR_MG_INTERACT.detect_and_ocr(ui.device.image) if '宝箱' in (r.ocr_text or '')]
        if not chests:
            if empty.start().reached():
                logger.info(f'T14 pl={spec.id}: no 宝箱 row left at the reward cluster, rewards taken')
                return True
            continue
        empty.clear()
        # 21:32:14 (mg-altar8) PL12062: the gold chest still offered its 宝箱 row at the centre after the tier claim
        # opened nothing. A sole row read twice in place belongs to the cluster: open it (twice at most).
        if len(chests) == 1 and taps < 2 and previous is not None and math.dist(previous, chests[0].center) <= 8.:
            from tasks.chest.chest import CHEST_INTERACTIONS

            logger.info(f'T14 pl={spec.id}: a chest row left at the reward cluster, opening it')
            if ui.interact_until_gone(CHEST_INTERACTIONS, wait=4.0, settle=0.6):
                ui.chest_count += 1
            taps += 1
            previous = None
            continue
        previous = chests[0].center if len(chests) == 1 else None
    return False
