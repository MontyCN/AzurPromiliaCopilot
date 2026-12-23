"""
Debug image of a stroll plan or of what a run swept: the map texture, the swept ground, the route, the landings and
the ground not swept by reason.

    from tasks.stroll.draw import draw_plan
    image = draw_plan(plan, teleports=activated)
    cv2.imwrite('plan_100000.png', cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
"""
import cv2
import numpy as np

from module.base.imread import imwrite
from tasks.map.keywords import Teleport
from tasks.map.resource.resource import load_map
from tasks.stroll.ground import FOG, GATED, MISSED, NO_LANDING, account_reach, map_ground

# RGB
COLOR_SWEPT = (60, 200, 90)
COLOR_REASON = {MISSED: (235, 50, 50), FOG: (90, 90, 120), GATED: (230, 150, 30), NO_LANDING: (170, 70, 200)}
COLOR_LANE = (255, 255, 255)
COLOR_APPROACH = (255, 210, 60)
COLOR_SCAN = (40, 140, 255)
COLOR_LANDING = (0, 230, 230)
COLOR_LOCKED = (120, 120, 120)
COLOR_TRACK = (255, 120, 0)


def _background(ground, scale):
    """The map texture on the frame of the coverage grid, `scale` image px per metre"""
    height = int(round(ground.shape[0] * ground.cell * scale))
    width = int(round(ground.shape[1] * ground.cell * scale))
    try:
        image = load_map(ground.plane)
        texture = image.image
    except FileNotFoundError:
        return np.full((height, width, 3), 40, np.uint8)
    ox, oz = ground.origin
    corners = ((0, 0), (1000, 0), (0, 1000))
    src = np.float32([image.world_to_image(ox + gx / scale, oz - gy / scale) for gx, gy in corners])
    dst = np.float32(corners)
    matrix = cv2.getAffineTransform(dst, src)
    return cv2.warpAffine(texture, matrix, (width, height), flags=cv2.WARP_INVERSE_MAP | cv2.INTER_AREA,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=(30, 30, 30))


def _px(ground, scale, points):
    ox, oz = ground.origin
    p = np.asarray(points, np.float64).reshape(-1, 2)
    return np.stack([(p[:, 0] - ox) * scale, (oz - p[:, 1]) * scale], axis=1)


def _tint(image, mask, color, alpha):
    if not mask.any():
        return
    image[mask] = (image[mask] * (1 - alpha) + np.array(color) * alpha).astype(np.uint8)


def draw_coverage(ground, swept, gaps_mask=None, scale=None):
    """
    Args:
        ground (MapGround):
        swept (np.ndarray): bool on the coverage grid
        gaps_mask (dict[str, np.ndarray]): reason -> bool mask of ground not swept
        scale (float): Image px per metre, default about 1200 px wide

    Returns:
        tuple[np.ndarray, float]: RGB image and its scale
    """
    if scale is None:
        scale = min(2., 1200. / (ground.shape[1] * ground.cell))
    image = _background(ground, scale)
    image = (image * 0.55).astype(np.uint8)
    size = (image.shape[1], image.shape[0])

    def up(mask):
        return cv2.resize(mask.astype(np.uint8), size, interpolation=cv2.INTER_NEAREST) > 0

    _tint(image, up(ground.ground & swept), COLOR_SWEPT, 0.45)
    for reason, mask in (gaps_mask or {}).items():
        _tint(image, up(mask), COLOR_REASON[reason], 0.7)
    return image, scale


def gap_masks(ground, swept, walkable, fogged, radius, gated=None):
    """
    Returns:
        dict[str, np.ndarray]: reason -> cells of ground not swept
    """
    todo = ground.ground & ~swept
    reach = ground.within(walkable, radius)
    fog = ground.fog(fogged)
    gated = np.zeros(ground.shape, bool) if gated is None else gated
    return {MISSED: todo & reach, FOG: todo & ~reach & fog, GATED: todo & ~reach & gated & ~fog,
            NO_LANDING: todo & ~reach & ~fog & ~gated}


def draw_plan(plan, teleports, swept=None, track=None, scans=None):
    """
    Args:
        plan (StrollPlan):
        teleports: Teleports the account has activated
        swept (np.ndarray): bool, what was swept (a run); None: what the plan sweeps
        track: [[(x, z), ...]] polylines walked (a run)
        scans: [(x, z)] where 集中 was used (a run)

    Returns:
        np.ndarray: RGB image
    """
    from tasks.stroll.planner import effective_radius, route_cover
    ground = map_ground(plan.plane)
    reach = account_reach(plan.plane, teleports)
    landings = reach.landings
    radius = effective_radius(plan.radius, plan.scan)
    if swept is None:
        swept = route_cover(ground, plan.legs, radius)
    image, scale = draw_coverage(ground, swept, gap_masks(ground, swept, reach.walkable, reach.fogged, radius,
                                                          gated=reach.gated))

    def line(points, color, thickness=1):
        if len(points) < 2:
            return
        px = np.round(_px(ground, scale, points) * 16).astype(np.int32)
        cv2.polylines(image, [px], False, color, thickness, lineType=cv2.LINE_AA, shift=4)

    for leg in plan.legs:
        if leg.origin is not None:
            approach = [leg.origin] + [(p[0], p[1]) for p in leg.stops[0].via] + [leg.start]
            line(approach, COLOR_APPROACH, 1)
        line(leg.polyline(approach=False), COLOR_LANE, 2 if leg.kind == 'lane' else 1)
        if leg.kind == 'spot':
            x, y = _px(ground, scale, [leg.start])[0]
            cv2.circle(image, (int(x), int(y)), 3, COLOR_LANE, -1, lineType=cv2.LINE_AA)
    for polyline in track or ():
        line(polyline, COLOR_TRACK, 1)
    for x, z in scans or ():
        px, py = _px(ground, scale, [(x, z)])[0]
        cv2.circle(image, (int(px), int(py)), 2, COLOR_SCAN, -1, lineType=cv2.LINE_AA)
    used = {t.id for t in landings}
    for teleport in Teleport.instances.values():
        if teleport.is_gate or not teleport.landing or teleport.arrival_plane_id != plan.plane:
            continue
        x, y = _px(ground, scale, [teleport.landing])[0]
        color = COLOR_LANDING if teleport.id in used else COLOR_LOCKED
        cv2.rectangle(image, (int(x) - 5, int(y) - 5), (int(x) + 5, int(y) + 5), color, 2)
    return image


def save_image(image, file):
    import os
    os.makedirs(os.path.dirname(file) or '.', exist_ok=True)
    imwrite(file, cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
