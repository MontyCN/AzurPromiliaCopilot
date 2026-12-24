"""Recognise a complete 奇波好伙伴 deal and check each pair against the next frame."""
from dataclasses import dataclass

import cv2
import numpy as np

from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.explore.asset import (
    MG_DRAWER_CHECKED, MG_DRAWER_GOLD, MG_DRAWER_START,
    MG_LINK_RESULT_EXIT, MG_LINK_RESULT_HEADER, MG_LINK_RESULT_THREE,
)
from module.base.button import ClickButton
from tasks.explore.minigames.look_time import EXIT_AGAIN
from tasks.map.world.world import FAILED


def _link_retry_drawer(ui):
    """PL20276: the silver tick obscures the silver chest, while gold is still unclaimed."""
    if ui.is_in_main() or ui.appear(POPUP_CONFIRM):
        return False
    if not ui.appear(MG_DRAWER_GOLD) or not ui.appear(MG_DRAWER_START):
        return False
    rows = ui.match_multi(MG_DRAWER_CHECKED, search=(820, 300, 866, 412))
    # T35 tick origins are y=325,357,389. Require exactly silver and bronze,
    # rejecting an already-complete challenge or a different drawer layout.
    return len(rows) == 2 and all(
        abs(row.area[0] - 835) <= 3 and abs(row.area[1] - y) <= 3
        for row, y in zip(rows, (357, 389))
    )


def start_link_retry(ui):
    """After the ordinary intro handler, confirm a remaining two-star drawer twice."""
    if not _link_retry_drawer(ui):
        return False
    for _ in ui.loop(skip_first=False, timeout=2.):
        return _link_retry_drawer(ui) and ui.appear_then_click(MG_DRAWER_START, interval=2.)
    return False


def _selected_texture(current, expected):
    if current @ expected >= .65:
        return True
    # PL20276, pair 16: the green rim changes the red/blue contrast of a small
    # light-blue icon. Its green channel retains the shape (.90, other faces < .34).
    a, b = current[1::3], expected[1::3]
    norm = np.linalg.norm(a) * np.linalg.norm(b)
    return norm > .05 and a @ b >= .84 * norm and current @ expected >= .50


def _layout(image, width, height, disabled, roi):
    """Fit the white card faces to the actual grid. PL20280 has a fully empty middle column."""
    if not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 3:
        return None
    left, top, right, bottom = roi
    if image.shape[0] < bottom or image.shape[1] < right:
        return None
    mask = cv2.inRange(image[top:bottom, left:right], (225, 225, 225), (255, 255, 255))
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    faces = [(int(left + x + w // 2), int(top + y + h // 2))
             for x, y, w, h, area in stats[1:]
             if 44 <= w <= 67 and 44 <= h <= 67 and abs(w - h) <= 3 and area > w * h * 0.30]
    if not faces or len(faces) != width * height - len(disabled):
        return None
    # All five layouts have cards at both ends of each axis. Interpolate through gaps,
    # but take each observed face's centre directly to avoid one-pixel sampling errors.
    xs, ys = zip(*faces)
    dx = (max(xs) - min(xs)) / (width - 1)
    dy = (max(ys) - min(ys)) / (height - 1)
    if not (48 <= dx <= 70 and 48 <= dy <= 70 and abs(dx - dy) <= 3):
        return None
    x0, y0 = min(xs), min(ys)
    centers = {(r, c): (round(x0 + c * dx), round(y0 + r * dy)) for r in range(height) for c in range(width)}
    holes = set(centers)
    for x, y in faces:
        cell = round((y - y0) / dy), round((x - x0) / dx)
        if cell not in holes or any(abs(a - b) > 2 for a, b in zip(centers[cell], (x, y))):
            return None
        centers[cell] = (x, y)
        holes.remove(cell)
    if holes != disabled and holes != {(height - 1 - r, c) for r, c in disabled}:
        return None
    return centers, holes, round(min(dx, dy) * 0.40)


def _features(image, centers, radius):
    if not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 3:
        return None
    patches = []
    for x, y in centers.values():
        crop = image[y - radius:y + radius, x - radius:x + radius]
        if crop.shape[:2] != (radius * 2, radius * 2):
            return None
        patches.append(cv2.resize(crop, (12, 12), interpolation=cv2.INTER_AREA))
    data = np.asarray(patches, np.float32).reshape(len(patches), -1, 3)
    colors = data.mean(axis=1)
    texture = (data - colors[:, None, :]).reshape(len(patches), -1)
    contrast = texture.std(axis=1)
    texture /= np.maximum(np.linalg.norm(texture, axis=1, keepdims=True), 1.)
    return colors, texture, contrast


@dataclass
class LinkBoard:
    grid: list
    centers: dict
    radius: int
    features: tuple
    holes: set
    centers_texture: np.ndarray

    def matches(self, image, removed=(), selected=None):
        """Check the green selection on exactly the first pick, then two empty card slots."""
        features = _features(image, self.centers, self.radius)
        if features is None:
            return False
        colors, texture, _ = features
        original, icons, _ = self.features
        correlation = (texture * icons).sum(axis=1)
        similar = (correlation >= 0.85) & (np.abs(colors - original).max(axis=1) <= 15.)
        # A dimmed board under a popup or an unrelated flat screen is not a cleared pair.
        background = original[[cell in self.holes for cell in self.centers]].mean(axis=0)
        for i, cell in enumerate(self.centers):
            r, c = cell
            if cell == selected:
                # PL20275: the selected face changes from ivory to green. Wait for the
                # video stream to acknowledge the tap before touching its partner.
                x, y = self.centers[cell]
                d = self.radius
                card = image[y - d:y + d, x - d:x + d]
                rim = np.concatenate((card[:4], card[-4:])).astype(np.int16)
                red, green, blue = cv2.split(rim)
                highlighted = (green > 150) & (green - red > 36) & (green - blue > 7)
                if highlighted.mean() < 0.6:
                    return False
                # The green background overwhelms small icons (PL20275: full-card
                # correlation 0.53, centre 0.70). Require the picture to persist.
                inner = _features(image, {cell: (x, y)}, self.radius // 2 - 1)
                if correlation[i] < 0.60 and not _selected_texture(inner[1][0], self.centers_texture[i]):
                    return False
                continue
            if self.grid[r][c] and cell not in removed:
                if not similar[i]:
                    return False
            else:
                # The selected card's glow overlaps the edge of the adjacent empty slot.
                x, y = self.centers[cell]
                middle = image[y - 10:y + 10, x - 10:x + 10]
                # Disabled cells are plain wood. Removed cards leave a darker recess
                # (PL20278: RGB 186/159/106 versus 203/173/121).
                expected = background if cell in self.holes else background - (17., 14., 15.)
                if np.mean(np.abs(middle - expected)) > 10.:
                    return False
        return True


def read_board(image, width, height, disabled, roi, amounts=None):
    """Use the observed grid and the deal's exact disabled cells and multiplicities.

    A picture belongs to a species only when every other member agrees. An unmatched,
    ambiguous or missing picture invalidates this frame instead of creating an extra pair.
    """
    if not (2 <= width <= 12 and 2 <= height <= 10):
        return None
    if not disabled or any(not (0 <= r < height and 0 <= c < width) for r, c in disabled):
        return None
    layout = _layout(image, width, height, disabled, roi)
    if layout is None:
        return None
    centers, holes, radius = layout
    features = _features(image, centers, radius)
    if features is None:
        return None
    colors, texture, contrast = features
    # PL20275: minimum within-species correlation 0.911, maximum across species 0.806.
    similar = (texture @ texture.T >= 0.85) & (np.abs(colors[:, None, :] - colors).max(axis=2) <= 15.)
    active = [i for i, cell in enumerate(centers) if cell not in holes]
    if len(active) % 2 or np.any(contrast[active] < 16.):
        return None
    if any(similar[r * width + c, active].any() for r, c in holes):
        return None
    labels = np.zeros(width * height, dtype=int)
    sizes = []
    for i in active:
        if labels[i]:
            continue
        group = np.flatnonzero(similar[i])
        if not len(group) or len(group) % 2 or not (similar[group] == similar[i]).all():
            return None
        sizes.append(len(group))
        labels[group] = len(sizes)
    if len(sizes) < 2 or (amounts is not None and sorted(sizes) != sorted(amounts)):
        return None
    inner = _features(image, centers, radius // 2 - 1)
    return LinkBoard(labels.reshape(height, width).tolist(), centers, radius, features, holes, inner[1])


# Seconds until a card that did not answer is touched again
CARD_AGAIN = 1.2


def _plan_pairs(grid):
    """Keep the original two-bend plan when complete. Retry different tie orders before any tap."""
    from tasks.explore.minigames.solvers_extra import solve_lianliankan_board

    count = sum(bool(v) for row in grid for v in row)
    if not count or count % 2:
        return []
    height, width = len(grid), len(grid[0])
    # A greedy deal can leave a crossed 2x2 square with no legal moves. Reflecting the
    # board changes which pairs are chosen first but preserves every legal connection.
    for rows, cols in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
        moves = solve_lianliankan_board([row[::cols] for row in grid[::rows]])
        if len(moves) * 2 == count:
            return [tuple((r if rows == 1 else height - 1 - r, c if cols == 1 else width - 1 - c)
                          for r, c in pair) for pair in moves]
    return []


def _click(ui, board, cell):
    x, y = board.centers[cell]
    ui.device.click(ClickButton((x - 6, y - 6, x + 6, y + 6), name=f'T35_{cell[0]}_{cell[1]}'))


def _finish(ui, spec, elapsed, gold_limit, *, three=False):
    if gold_limit:
        logger.info(f'T35 pl={spec.id}: last pair at {elapsed:.1f}s, gold limit {gold_limit}s, three stars={three}')
    else:
        logger.info(f'T{spec.type:02d} pl={spec.id}: three stars={three}')
    from tasks.explore.minigames.rewards import collect_result

    return collect_result(ui, spec, gold=three and elapsed <= gold_limit)


def _result(ui, spec, elapsed, gold_limit):
    # PL20278: the exit button appears three frames before the third star lights up.
    # Require the lit rightmost star twice. An early exit forfeits that observation.
    seen = 0
    exited = False
    again = Timer(EXIT_AGAIN)
    animation = Timer(3.2)
    for _ in ui.loop(skip_first=False, timeout=14.):
        if ui.appear(POPUP_CONFIRM):
            return FAILED
        if ui.is_in_main():
            return _finish(ui, spec, elapsed, gold_limit, three=seen >= 2)
        if exited:
            if again.reached() and ui.appear(MG_LINK_RESULT_HEADER) and ui.appear(MG_LINK_RESULT_EXIT):
                ui.device.click(MG_LINK_RESULT_EXIT)
                again.reset()
            continue
        if not ui.appear(MG_LINK_RESULT_HEADER) or not ui.appear(MG_LINK_RESULT_EXIT):
            seen = 0
            animation.clear()
            continue
        animation.start()
        seen = seen + 1 if ui.appear(MG_LINK_RESULT_THREE) else 0
        if seen >= 2 or (seen == 0 and animation.reached()):
            ui.device.click(MG_LINK_RESULT_EXIT)
            exited = True
            again.reset()
    return FAILED


def play_board(ui, spec, roi):
    from tasks.explore.minigames.solvers_extra import parse_t35_disabled_cells

    params = spec.parsed_params()
    try:
        width, height = int(params['boardWidth']), int(params['boardHeight'])
        amounts = [int(n) for n in params['cardAmountsStr'].split(',') if int(n)]
        disabled = parse_t35_disabled_cells(params['disabledCells'])
        limit = int(params['timeLimit'])
        gold_limit = int(params['tier3'])
    except (KeyError, ValueError):
        return FAILED
    if not 0 < gold_limit <= limit or not amounts or any(n <= 0 or n % 2 for n in amounts):
        return FAILED
    if sum(amounts) + len(disabled) != width * height:
        return FAILED
    budget = Timer(limit).start()
    board = None
    for _ in ui.loop(skip_first=False, timeout=8.):
        if ui.appear(POPUP_CONFIRM):
            return FAILED
        if ui.is_in_main():
            board = None
            continue
        if board and board.matches(ui.device.image):
            break
        board = read_board(ui.device.image, width, height, disabled, roi, amounts)
    else:
        logger.warning(f'T35 pl={spec.id}: no verified {width}x{height} deal')
        return FAILED

    plan = _plan_pairs(board.grid)
    if not plan:
        logger.warning(f'T35 pl={spec.id}: no complete plan, leaving this deal untouched')
        return FAILED
    for index, pair in enumerate(plan):
        if budget.reached():
            return FAILED
        _click(ui, board, pair[0])
        again = Timer(CARD_AGAIN).start()
        for _ in ui.loop(skip_first=False, timeout=3.5):
            if ui.is_in_main() or ui.appear(POPUP_CONFIRM):
                return FAILED
            if board.matches(ui.device.image, selected=pair[0]):
                _click(ui, board, pair[1])
                elapsed = budget.current_time()
                again.reset()
                break
            if again.reached() and board.matches(ui.device.image):
                # No card is green: the touch was lost, a second one cannot take the choice back
                _click(ui, board, pair[0])
                again.reset()
        else:
            logger.warning(f'T35 pl={spec.id}: selection at {pair[0]} not confirmed')
            return FAILED
        last = index + 1 == len(plan)
        # A full-board match already verifies both recesses and every other icon.
        # Recheck those recesses with the next green selection before tapping its
        # partner. Only the last pair lacks a following selection (PL20276: 32 pairs
        # in 80s, so waiting for 31 extra screenshots can cost the third star).
        required = 2 if last else 1
        confirmed = 0
        for _ in ui.loop(skip_first=False, timeout=5.):
            if ui.appear(POPUP_CONFIRM):
                return FAILED
            if ui.is_in_main():
                return _finish(ui, spec, elapsed, gold_limit) if last else FAILED
            if last and ui.appear(MG_LINK_RESULT_HEADER) and ui.appear(MG_LINK_RESULT_EXIT):
                return _result(ui, spec, elapsed, gold_limit)
            confirmed = confirmed + 1 if board.matches(ui.device.image, removed=pair) else 0
            if confirmed >= required:
                for r, c in pair:
                    board.grid[r][c] = 0
                logger.info(f'T35 pl={spec.id}: pair {index + 1} cleared {pair}')
                break
            if again.reached() and board.matches(ui.device.image, selected=pair[0]):
                _click(ui, board, pair[1])
                elapsed = budget.current_time()
                again.reset()
        else:
            logger.warning(f'T35 pl={spec.id}: pair {pair} did not clear')
            return FAILED
    return _result(ui, spec, elapsed, gold_limit)
