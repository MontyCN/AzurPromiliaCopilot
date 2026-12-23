"""Clear already unlocked lids at the cave entrance before Guagua's transformation."""
import math
import re
import time

from alasio.logger import logger

from assets.base.popup.asset import GET_REWARD, POPUP_CONFIRM
from assets.explore.asset import MG_RACE_CRYSTAL
from module.base.lang import game_lang
from module.ocr.ocr import Ocr
from tasks.chest.chest import CHEST_INTERACTIONS
from tasks.chest.indicator import chest_indicators
from tasks.combat.enemy import enemy_bars
from tasks.explore.minigames.camp_chest import _saddle_colour, linked_lid
from tasks.explore.minigames.camps import _close_plate, _protected
from tasks.explore.minigames.chick_first_flight import _LIDS, _fresh
from tasks.explore.minigames.data import minigame_spec
from tasks.explore.minigames.rewards import OCR_RACE_CRYSTALS
from tasks.map.keywords import WorldInteraction_23
from tasks.map.resource.resource import angle_diff, bearing
from tasks.map.route.navmesh import WATER_TAG
from tasks.map.route.record import RouteRecord
from tasks.map.route.target import select_targets

OCR_CAVE_DROPS = Ocr((163, 521, 412, 663), name='OCR_CAVE_DROPS')
_STAND = (187.59, -473.92)
_CLOSE = (186.95, -474.68)


def _close_view(fix):
    return (math.dist(fix.position, _CLOSE) <= .22 and 216. <= fix.camera <= 226.
            and fix.similarity >= .91 and fix.inlier >= .68)


def _layout(spec):
    if (game_lang() != 'cn' or spec != minigame_spec(10105) or spec.plane != 100000 or spec.type != 5
            or spec.reward != '6001301|6001201|6001101' or spec.scores != (1, 2, 3)
            or spec.parsed_params() != {'maxGoals': '19', 'tier1': '11', 'tier2': '15', 'tier3': '19'}):
        return False
    for i, spawner in enumerate((50000, 50010, 50030)):
        lids = spec.objects_by_tag(f'chest_{i}')
        if (len(lids) != 1 or lids[0].spawner != spawner
                or spec.object_world_pos(lids[0])[:2] != _LIDS[i]
                or not 130. <= spec.object_world_pos(lids[0])[2] <= 130.25):
            return False
    return True


def _view(ui, image, *, turned=False):
    if (getattr(image, 'shape', None) != (720, 1280, 3) or not ui.is_in_main() or ui._mg_is_challenge_hud()
            or ui.is_world_dead() or not ui.is_hp_bar() or not .9 <= ui.hp_ratio() <= 1.
            or ui.is_flying() or ui.is_mounted() or ui.joystick.is_down or _saddle_colour(image) != 'white'
            or ui.is_field_locked_on(image) or ui.is_auto_fighting() or ui.is_combo()
            or _protected(ui) or _close_plate(image) or enemy_bars(image) or ui.device.image is not image):
        return None
    fix = ui.minimap.update(image, rotation=False)
    here = fix.position
    if (not fix.local or fix.plane != 100000 or here is None
            or fix.camera is None or not (199. if turned else 213.) <= fix.camera <= 232.
            or not (fix.similarity >= .89 and fix.inlier >= .6)
            or not (math.dist(here, _STAND) <= .34 or _close_view(fix))
            or math.dist(here, _LIDS[2]) < 3.85 or ui.nav_gate_at(100000, here)):
        return None
    # Both the cave and the surface above it occur in this mesh column.
    # Never substitute the upper surface for the tracked player height.
    height = ui.nav_height_here(here)
    mesh = getattr(ui.nav_walk(100000), 'mesh', None)
    if (height is None or not 129.7 <= height <= 130.8 or mesh is None
            or mesh.vertex_y is None or mesh.tags is None):
        return None
    levels = [mesh.height(t, here) for t in mesh.candidates(here)
              if mesh.contains(t, here) and mesh.tags[t] != WATER_TAG]
    if any(abs(h-height) <= .5 for h in levels) and any(183. <= h <= 187. for h in levels):
        return fix
    return None


def _markers(ui, fix):
    """Project both lids from the trailing camera. At 219° the discs fell at x=620 and 848."""
    visible = {}
    close = _close_view(fix)
    for icon in chest_indicators(ui):
        if icon.distance is None:
            return None
        if icon.distance > 6:
            continue
        x, y = icon.point
        if (icon.side or not 327 <= y <= 377 or linked_lid(ui.device.image, icon)):
            return None
        # 05:02:15: the final approach coasted 1m towards the first
        # chest. Each disc has a distinct range at this stand.
        if close:
            i = icon.distance - 1
            if (i not in (0, 1) or i in visible or math.dist(icon.point, ((634, 376), (912, 373))[i]) > 18.
                    or abs(math.dist(fix.position, _LIDS[i])-icon.distance) > .55):
                return None
            visible[i] = icon.point
            continue
        if icon.distance != 2:
            return None
        matches = []
        for i, pos in enumerate(_LIDS[:2]):
            dist = math.dist(fix.position, pos)
            angle = math.radians(angle_diff(bearing(fix.position, pos), fix.camera))
            u = 640 + 910 * dist * math.sin(angle) / (5.5 + dist * math.cos(angle))
            if abs(u-x) <= 35 and abs(dist-icon.distance) <= .98:
                matches.append(i)
        if len(matches) != 1 or matches[0] in visible:
            return None
        visible[matches[0]] = icon.point
    return visible


def _rows(ui, markers):
    from tasks.explore.minigames.runner import OCR_MG_INTERACT

    labels = [r for r in OCR_MG_INTERACT.detect_and_ocr(ui.device.image) if 292 <= r.center[1] <= 435]
    rows = ui.interact_rows(CHEST_INTERACTIONS)
    if markers and 1 in markers and math.dist(markers[1], (912, 373)) <= 18.:
        # The 2m label on the right can be in the same OCR strip
        # as the second action. Require the exact disc directly over it.
        x, y = markers[1]
        labels = [r for r in labels if not (r.ocr_text.strip() == '2m' and r.score >= .96
                                             and math.dist(r.center, (x, y+23)) <= 4.)]
    if (markers and set(markers) == {0, 1} and math.dist(markers[1], (810, 340)) <= 27.
            and len(labels) in (1, 2) and len(rows) == 1 and rows[0].matched_keyword == WorldInteraction_23
            and labels[-1].ocr_text.strip() == '宝箱' and min(labels[-1].score, rows[0].score) >= .94
            and (len(labels) == 1 or math.dist(labels[0].center, (809, 340)) <= 12.)
            and math.dist(labels[-1].center, (809, 390)) <= 8. and math.dist(rows[0].center, labels[-1].center) <= 6.):
        # 03:33:45: the same disc obscured a whole row and then one
        # character at 218°. Only turn until both labels can be read.
        return 'covered'
    if len(labels) != len(rows) or len(rows) > 2:
        return None
    for label, row, y in zip(labels, rows, (340, 390) if len(rows) == 2 else (364,)):
        if (row.matched_keyword != WorldInteraction_23 or label.ocr_text.strip() != '宝箱'
                or row.ocr_text.strip() not in ('宝箱', WorldInteraction_23.cn)
                or min(label.score, row.score) < .94 or math.dist(label.center, row.center) > 6.
                or math.dist(row.center, (809, y)) > 8.):
            return None
    return rows


def _drops(image):
    # 6001301 has no central crystal animation. Only these dynamic
    # amounts distinguish its drops from the silver and gold sets.
    return any(r.score >= .94 and re.fullmatch(r'(尤尼[xX×]100|普通的星结卡[xX×]1)',
                                               r.ocr_text.replace(' ', ''))
               for r in OCR_CAVE_DROPS.detect_and_ocr(image))


def clear_lower_lids(ui, spec):
    """No movement or retries. Only a new drop and matching row and marker loss count."""
    record = getattr(ui, '_active_route_record', None)
    if not isinstance(record, RouteRecord) or not _layout(spec) or not ui._has_nav_context():
        return True
    key = spec.to_route_target().key
    entry = record.entries.get(key, {})
    progress = entry.get('rewards', {})
    if (entry.get('status') not in ('failed', 'skipped') or entry.get('taken') or not isinstance(progress, dict)
            or progress and (set(progress) != {'opened'} or type(progress['opened']) is not int
                             or progress['opened'] != 1)):
        return True
    initial = ui.minimap.position
    if initial is None or (math.dist(initial, _STAND) > .45 and math.dist(initial, _CLOSE) > .3):
        return True
    objects = select_targets(spec.plane, categories=['chest', 'enemy_fixed', 'enemy_random', 'boss', 'kibo'])
    if not objects or any(math.dist(o.position, initial) <= 10. for o in objects):
        return False
    previous = tapped = covered = None
    turned = False
    bronze = silver = False
    hp = 0.
    for _ in ui.loop(skip_first=False, timeout=24.):
        image = ui.device.image
        if (ui.appear(POPUP_CONFIRM) or ui.appear(GET_REWARD) or ui.is_field_combat()
                or record.entries.get(key) is not entry):
            return False
        fix = _view(ui, image, turned=turned)
        if fix is None or ui.hp_ratio() < hp:
            return False
        hp = ui.hp_ratio()
        if tapped and math.dist(tapped[0], fix.position) > .25:
            return False
        crystal = ui.appear(MG_RACE_CRYSTAL)
        drop = _drops(image)
        if crystal or drop:
            covered = None
            if not tapped:
                return False
            if crystal:
                amount = OCR_RACE_CRYSTALS.ocr_single_line(image).strip()
                if amount.isdecimal() and amount != '10':
                    return False
                silver |= amount == '10'
            bronze |= drop
            previous = None
            continue
        start = time.monotonic()
        markers = _markers(ui, fix)
        rows = _rows(ui, markers)
        earlier, covered = covered, None
        if (markers is None or rows is None or ui.device.image is not image or time.monotonic()-start > 1.5):
            previous = None
            continue
        if rows == 'covered':
            if tapped or turned:
                return False
            previous = None
            if (earlier and math.dist(earlier[0], fix.position) <= .2 and abs(earlier[1]-fix.camera) <= 2.
                    and _fresh(earlier[2], image) and all(math.dist(markers[k], earlier[3][k]) <= 8. for k in markers)):
                # The discs moved about 3 px per degree between the
                # two arrivals. Move the right disc well clear of the strip.
                turn = min(17., max(10., (861.-markers[1][0])/2.1))
                logger.info(f'T05 pl=10105: clearing the covered row at {markers[1]}, camera={fix.camera:.1f}°')
                ui.joystick.camera_turn(-turn)
                turned = True
            else:
                covered = fix.position, fix.camera, image, markers
            continue
        if len(rows) != len(markers):
            previous = None
            continue
        prior, previous = previous, (fix.position, fix.camera, markers, rows, image)
        if (prior is None or not _fresh(prior[4], image) or math.dist(prior[0], fix.position) > .2
                or abs(angle_diff(prior[1], fix.camera)) > 3. or markers.keys() != prior[2].keys()
                or any(math.dist(p, prior[2][k]) > 8. for k, p in markers.items())
                or any(math.dist(a.center, b.center) > 5. for a, b in zip(rows, prior[3]))):
            continue
        if tapped:
            missing = tapped[1] - markers.keys()
            if not missing:
                continue
            if len(missing) != 1 or not markers.keys() < tapped[1] or not (bronze if 0 in missing else silver):
                return False
            ui.chest_count += 1
            progress['opened'] = progress.get('opened', 0) + 1
            entry['rewards'] = progress
            record.save()
            logger.info(f'T05 pl=10105: verified lower chest {missing.pop()} before transforming')
            if not rows:
                return True
            previous = tapped = None
            bronze = silver = False
            continue
        if not rows:
            return True
        if len(rows) + progress.get('opened', 0) > 2 or ui.appear(POPUP_CONFIRM) or image is not ui.device.image:
            return False
        logger.info(f'T05 pl=10105: {len(rows)} low chests at the cave entrance, opening one')
        ui.device.click(rows[-1].button)
        tapped = fix.position, set(markers)
        previous = None
    return False
