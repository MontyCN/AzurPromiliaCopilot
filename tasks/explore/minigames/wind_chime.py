"""Wind chimes. Follow the short segments between the actual flowers, on foot."""
import math
from types import SimpleNamespace

import cv2
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import MG_STRONGHOLD_TREASURE, MG_SUBMAP_CHALLENGE_CHECK, MG_SUBMAP_RESTART
from module.base.lang import game_lang
from tasks.chest.chest import CHEST_INTERACTIONS
from tasks.combat.enemy import enemy_bars
from tasks.combat.field import FIGHT_KIBO
from tasks.explore.minigames.camps import _close_plate
from tasks.map.control.waypoint import Waypoint
from tasks.map.world.world import DONE, FAILED, SKIP

ENTRY_ROWS = ('风铃草', '光点群息灵', '调查', '調べる')


def flowers(spec):
    """The melody has one note per flc. des is a controller, up to 100 m from the real finish."""
    nodes = sorted(spec.objects_by_spawner(6021140), key=lambda o: o.idx)
    notes = spec.parsed_params().get('FlowerTriggerMelody', '').split('*')
    if not nodes or len(nodes) != len(notes) or len({o.idx for o in nodes}) != len(nodes):
        return []
    return [spec.object_world_pos(o) for o in nodes]


def _active(ui):
    # PL10191 overlaps the 11025 stronghold. All nine previous failure frames
    # show its treasure objective, including seven with the shared header.
    return not ui.appear(MG_STRONGHOLD_TREASURE) and (
        ui._mg_is_challenge_hud() or ui.match_white(MG_SUBMAP_CHALLENGE_CHECK, similarity=.83)
        or ui.appear(MG_SUBMAP_RESTART, similarity=.78))


def _position(ui):
    fix = ui.minimap.update(ui.device.image, rotation=False)
    if fix.position is None or not fix.local or fix.similarity < .68 or fix.inlier < .42:
        return None
    return fix


def _sprite_badge(image):
    """Track the red-and-white world marker above the sprite. Its disappearance only buys time."""
    if getattr(image, 'shape', ()) != (720, 1280, 3):
        return False
    area = image[125:300, 360:920]
    r, g, b = cv2.split(area)
    red = (r > 141) & (cv2.subtract(r, g) > 47) & (cv2.subtract(r, b) > 44)
    white = area.min(axis=2) > 180

    def density(mask):
        return cv2.boxFilter(mask.astype('uint8'), cv2.CV_32F, (50, 50), normalize=False,
                             borderType=cv2.BORDER_CONSTANT)

    return bool(((density(red) >= 450) & (density(white) >= 550)).any())


def safe_sprite_action(ui, start):
    """A missing interaction alone does not permit a throw in combat or next to a wild Kibo.

    PL10113 12-15 06:37: the only plate was a Lv.12 加多利 far up the meadow (a 0.75 small plate at y=190),
    and the throw was refused. A far plate is not in the throw's way; a close ring, a special kibo or an
    enemy bar still stop it.
    """
    if not ui.is_in_main() or ui.is_field_combat() or ui.is_combo() or ui.appear(POPUP_CONFIRM):
        return False
    if ui.appear(MG_STRONGHOLD_TREASURE) or _active(ui):
        return False
    fix = _position(ui)
    if not fix or math.dist(fix.position, start[:2]) > 2.5:
        return False
    image = ui.device.image
    if ui.field_special_kibo() is not None or _close_plate(image) or enemy_bars(image):
        return False
    if ui.field_kibo_plates():
        logger.info('T06: far wild kibo plate, throwing at the sprite only')
    height = ui.nav_height_here(fix.position)
    return height is None or abs(height - start[2]) <= 3


def _read_entry(ui, spec, start, timeout):
    """Tap the sign's row after two identical reads at the sprite."""
    from tasks.explore.minigames.runner import find_safe_interact_row
    from tasks.explore.minigames.wind_contact import entry_risk

    previous = None
    glimpsed = False
    for _ in ui.loop(skip_first=False, timeout=timeout):
        if not ui.is_in_main() or ui.appear(POPUP_CONFIRM):
            return FAILED
        if ui.is_field_combat() or ui.is_combo() or _active(ui):
            return SKIP
        fix = _position(ui)
        if not fix or math.dist(fix.position, start[:2]) > 2.5:
            previous = None
            continue
        height = ui.nav_height_here(fix.position)
        if height is not None and abs(height - start[2]) > 3.:
            return FAILED
        hit = find_safe_interact_row(ui.device.image, keywords=ENTRY_ROWS)
        if not hit:
            previous = None
            continue
        if hit[0] not in ENTRY_ROWS:
            return SKIP
        glimpsed = True
        if previous == hit[0]:
            if entry_risk(ui):
                return SKIP
            logger.info(f'T06 pl={spec.id}: {hit[0]} at {fix.position}')
            ui.device.click(hit[1])
            return True
        previous = hit[0]
    # A flickering interaction can mean the follower is already in place.
    # Never substitute a throw when the sign was visible but not confirmed.
    return FAILED if glimpsed else None


def start_trail(ui, spec, starter):
    """Several signs offer 调查 on arrival. Try that row before repositioning or using a follower."""
    start = spec.object_world_pos(starter)
    if not ui.is_in_main() or ui.appear(POPUP_CONFIRM) or ui.is_field_combat():
        return FAILED
    if _active(ui) or ui.is_combo():
        logger.info(f'T06 pl={spec.id}: other challenge or combat at the entrance')
        return SKIP
    row = _read_entry(ui, spec, start, 2.5)
    if row is not None:
        return row
    if spec.id == 10191 and game_lang() == 'cn':
        # The road and the floating island share the same horizontal
        # coordinates. Missing the upper prompt cannot authorise a cast.
        from tasks.explore.minigames.wind_ledge import under_island

        fix = _position(ui)
        if fix and under_island(ui.device.image, fix.position):
            logger.warning(f'T06 pl=10191: under the island at {fix.position}, the sign is 142 m above')
            return FAILED
    ui._mg_move_to(spec.plane, start, threshold=1.05, allow_fly=False, speed='walk', timeout=10.)
    if not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM):
        return FAILED
    if _active(ui) or ui.is_combo():
        return SKIP
    # An approach may time out within interaction range, or overshoot. Check
    # the fresh position before facing the sprite and before any follower input.
    fix = _position(ui)
    if not fix or math.dist(fix.position, start[:2]) > 2.5:
        return FAILED
    ui._mg_face_nearby(start)
    row = _read_entry(ui, spec, start, 2.5)
    if row is not None:
        return row
    if spec.id == 10113 and game_lang() == 'cn':
        # Four arrivals (12-14 22:00, 12-15 06:02 / 06:37, 12-16 13:10): no sprite, no row and no world tent
        # above the sign, unlike every open board. 15:40 from 18 m out the radar showed its tent ticked.
        # Read it from the 倚风林地 node landing the route came from, 22 m south-east.
        from tasks.explore.minigames.wind_contact import read_lower_tick

        ui._mg_move_to(spec.plane, (293.54, -338.08, 144.73), threshold=2., allow_fly=False, timeout=12.)
        tick = read_lower_tick(ui)
        logger.info(f'T06 pl=10113: radar tent beside 10194 reads ticked={tick}')
        return DONE if tick is True else SKIP
    if starter.tag != 'qikbo' or not safe_sprite_action(ui, start):
        return SKIP
    if not ui.follower_set(True) or not safe_sprite_action(ui, start):
        return SKIP
    ui._aim_at_puzzle_target(SimpleNamespace(position=start[:2]))
    row = _read_entry(ui, spec, start, 2.)
    if row is not None:
        return row
    if not safe_sprite_action(ui, start):
        return SKIP
    # PL10114: the first successful prompt appeared two seconds after the
    # follower landed. Never repeat the cast when there is no response.
    logger.info(f'T06 pl={spec.id}: throwing the follower at the sprite')
    ui.device.click(FIGHT_KIBO)
    ui._mg_settle(1.2)
    row = _read_entry(ui, spec, start, 4.)
    if row is None:
        ui._mg_diag(spec, 'no_trigger')
        logger.info(f'T06 pl={spec.id}: no interaction after the follower')
        return FAILED
    return row


def accepted(ui, spec):
    """The sign's row goes away when the sprite takes off. There is no challenge header for this type.

    Returns True, False, or 'fight' when something attacks at the sign.

    12-10..12-11 (13 boards cleared): tap 调查, run the flowers in board order, open the chest. Every later
    attempt that waited for a timed header (12-13..12-15, 20215/20219/10114) or for each flower's beam stood
    still while the sprite played the melody, and failed.
    """
    from tasks.explore.minigames.runner import find_safe_interact_row

    gone = Timer(.7, count=1)
    retapped = False
    seen = Timer(1.5).start()
    for _ in ui.loop(skip_first=False, timeout=Timer(5.)):
        if ui.appear(POPUP_CONFIRM):
            return False
        if ui.is_field_combat():
            # PL10191 13:09:37 (12-16): a guard of the 11025 nest on the island attacked right after the tap.
            logger.info(f'T06 pl={spec.id}: attacked at the sign')
            return 'fight'
        if not ui.is_in_main():
            ui.handle_guide_card()
            gone.clear()
            continue
        if _active(ui):
            return True
        hit = find_safe_interact_row(ui.device.image, keywords=ENTRY_ROWS)
        if hit is None:
            if gone.start().reached():
                return True
            continue
        gone.clear()
        if hit[0] in ('调查', '調べる') and seen.reached() and not retapped:
            logger.info(f'T06 pl={spec.id}: the row is still there, tapping it again')
            ui.device.click(hit[1])
            retapped = True
            seen.reset()
    logger.info(f'T06 pl={spec.id}: the sign row never went away')
    ui._mg_diag(spec, 'after_investigate')
    return False


def climb_gap(walk, a, b):
    """PL20215 rises 4.6 m across a 3.7 m blocked gap. PL10169 climbs a continuous slope."""
    if walk is None or b[2] - a[2] < 3.5 or walk.line(a[:2], b[:2]).blocked < 2:
        return False
    route = walk.mesh_route(a[:2], b[:2], radius=1.2, heights=(a[2], b[2]))
    return route is not None and route.status == 'no_route'


def _reward(ui, spec):
    """Only the chest at this challenge's finish is evidence. Never harvest an unrelated field chest."""
    chests = spec.objects_by_spawner(50030)
    if len(chests) != 1:
        return FAILED
    pos = spec.object_world_pos(chests[0])
    ui._mg_settle(.7)
    # 10191's sign is inside the 11025 nest: its objective header may stay up after the nest guards' fight.
    if not ui.is_in_main() or ui.is_field_combat() or ui.appear(POPUP_CONFIRM):
        return FAILED
    ui._mg_move_to(spec.plane, pos, threshold=1.45, allow_fly=False, timeout=12.)
    previous = None
    for _ in ui.loop(skip_first=False, timeout=Timer(5.)):
        if not ui.is_in_main() or ui.is_field_combat() or _active(ui) or ui.appear(POPUP_CONFIRM):
            previous = None
            continue
        fix = _position(ui)
        if not fix or math.dist(fix.position, pos[:2]) > 2.2:
            previous = None
            continue
        if previous is not None and math.dist(previous, fix.position) <= .45:
            if ui.interact_until_gone(CHEST_INTERACTIONS, wait=3., settle=.6):
                ui.chest_count += 1
                return DONE
            return FAILED
        previous = fix.position
    return FAILED


def _run(ui, spec, batch):
    """The proven sprint: one multi-waypoint pass on foot, no braking at each flower."""
    mount = ui.map_mount
    try:
        ui.map_mount = False
        return ui._mg_sprint_batch(spec.plane, [(p, 1.45) for p in batch], timeout=12.)
    finally:
        ui.map_mount = mount


def short_cut(walk, a, b):
    """A short leg the walk grid would go a long way round.

    PL10114 13:07 (12-16): flower 8 to 9 is 8.1 m over a rock top with no mesh, 9 to 12 cross shallow water;
    the planner took 16, 12, 13 and 8 via points and the run fell apart there. Flowers stand where a player walks
    from one to the next, so a short leg is walked straight, jumping when held up.
    """
    if walk is None or math.dist(a[:2], b[:2]) > 10. or abs(b[2] - a[2]) > 3.:
        return False
    line = walk.line(a[:2], b[:2])
    return bool(line.is_blocked or line.water or line.steep or off_mesh(walk, b))


def off_mesh(walk, p):
    """No walkable surface at the flower's own height: 10114 flower 15 on the tree root, 2.8 m up."""
    mesh = getattr(walk, 'mesh', None)
    if mesh is None or mesh.vertex_y is None:
        return False
    return not any(mesh.contains(t, p[:2]) and abs(float(mesh.height(t, p[:2])) - p[2]) <= 1.
                   for t in mesh.candidates(p[:2]))


def _direct(ui, pos):
    """Run straight at a flower. `end=False` lets the walk jump when it makes no progress."""
    waypoint = Waypoint(pos[:2], threshold=1.2, height=pos[2], speed='run', timeout=8., precise=True)
    ui.device.screenshot_interval_set(ui.GOTO_SCREENSHOT_INTERVAL)
    try:
        with ui.joystick:
            result = ui._goto(waypoint, end=False)
    finally:
        ui.device.screenshot_interval_set()
    return result == ['arrive']


def _near(ui, pos, radius):
    fix = _position(ui)
    return fix is not None and math.dist(fix.position, pos[:2]) <= radius


def _climb(ui, spec, pos):
    """PL20215 flower 6: 4.6 m up. 12-11 a held-up run jumped onto it in 9 s; 12-16 the flight took 50 s."""
    logger.info(f'T06 pl={spec.id}: climbing the disconnected ledge at {pos}')
    if _direct(ui, pos):
        height = ui.nav_height_here(ui.minimap.position) if ui.minimap.position else None
        if height is None or abs(height - pos[2]) <= 2.:
            return True
    if spec.forbid_fly or not ui.is_in_main() or not ui.collectible_flight_enabled(spec.plane):
        return False
    if not ui._mg_move_to(spec.plane, pos, threshold=1.4, allow_fly=True, timeout=12.):
        return False
    ui._mg_dismount()
    # Landing can carry the character beyond the ledge. Verify the last
    # flower again before starting the upper segment on foot.
    landed = _position(ui)
    if not landed or math.dist(landed.position, pos[:2]) > 1.45:
        return False
    height = ui.nav_height_here(landed.position)
    return height is None or abs(height - pos[2]) <= 2.


def run_trail(ui, spec, start, path):
    taken = accepted(ui, spec)
    if taken is not True:
        return taken or FAILED
    logger.info(f'T06 pl={spec.id}: following {len(path)} flowers in board order')
    walk = ui.nav_walk(spec.plane)
    batch = []
    previous = start
    for index, pos in enumerate(path):
        gap = climb_gap(walk, previous, pos)
        if gap or short_cut(walk, previous, pos):
            if batch and not _run(ui, spec, batch):
                logger.info(f'T06 pl={spec.id}: the flower run stopped before flower {index}')
                return FAILED
            batch.clear()
            if gap:
                reached = _climb(ui, spec, pos)
            elif off_mesh(walk, pos):
                # Nothing to plan to: run at it again, the second run jumps again.
                reached = _direct(ui, pos) or _direct(ui, pos)
            else:
                reached = _direct(ui, pos) or ui._mg_move_to(
                    spec.plane, pos, threshold=1.45, allow_fly=False, speed='run', timeout=12.)
            # The last flower can stand on a rock out of the walk's reach (10114 flower 15, 2.8 m up,
            # held up 1.9 m away). The chest is the only evidence, so look for it from there.
            if not reached and not (index == len(path) - 1 and _near(ui, pos, 2.5)):
                logger.info(f'T06 pl={spec.id}: flower {index + 1} not reached')
                return 'fight' if ui.is_field_combat() else FAILED
        else:
            batch.append(pos)
        previous = pos
    if batch and not _run(ui, spec, batch) and not _near(ui, path[-1], 2.5):
        logger.info(f'T06 pl={spec.id}: the flower run stopped')
        return 'fight' if ui.is_field_combat() else FAILED
    if ui.is_field_combat():
        # PL10191 17:47 (12-16): the 11025 nest's bird and kibo engaged past flower 5; the walk kept running
        # through the fight and no chest came.
        logger.info(f'T06 pl={spec.id}: fighting at the end of the run')
        return 'fight'
    return _reward(ui, spec)
