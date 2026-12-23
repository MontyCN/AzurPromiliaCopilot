from collections import Counter
from functools import cache
import os
import re
import time

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.ext import env
from alasio.logger import logger

from assets.home.produce.asset import BUILDING_COLLECT
from module.base.server_day import server_day
from module.base.button import ClickButton
from module.base.lang import game_lang
from module.base.words import has_word
from module.config.config_file import ConfigFile
from module.ocr.ocr import Ocr
from module.ui.draggable_list import DragList
from tasks.base.page import page_home_building
from tasks.home.base import HomeUI
from tasks.home.keywords import HomeBuilding

# Tiles of 建筑管理, tab 生产建筑: 3 columns, dragged ~1.5-1.8 rows per swipe without skipping a row
BUILDING_LIST = (60, 85, 1040, 660)
OCR_BUILDING_LIST = Ocr(BUILDING_LIST, name='OCR_BUILDING_LIST')
# The finger stays off the 一键收取 chest at the bottom left (x 22-160): it swallows a drag, and two of them were
# taken for the end of the list (12-16 to 12-22: 23 of 44 drags from the left edge moved nothing, one in ten from the
# middle)
BUILDING_LIST_DRAG = DragList('BUILDING_LIST', BUILDING_LIST, drag_vector=(0.65, 0.78), drag_area=(175, 85, 950, 660))
# The ribbon under a tile, 空闲中 or 工作中, from the top left corner of the name: right, down
TILE_STATE = (60, 105, 125, 150)
TILE_IDLE = '空闲中'

LIST_COLUMNS = 3
LIST_COLUMN_DX, LIST_ROW_DY = 289, 255
# NO.1 with the list at its top, the label of a tile (NO.x and the name under it) from there, right, down. A tile is
# opened with its label between these y: the label and the ground under it are in view
LIST_LABEL = (171, 147)
LIST_ROW_PITCH = 256
TILE_LABEL = (-12, -30, 255, 64)
TILE_LABEL_Y = (100, 500)
# ... this far from the middle of them is still between them
TILE_LABEL_NEAR = 180
LABEL_NUMBER = re.compile(r'^N[OU0]\.?(\d+)$')
LAYOUT_RESCAN_TTL = 6 * 3600
# buildingPixelIcon sprites are drawn at ~0.88x source size on the isometric grass diamonds
BUILDING_SPRITE_SCALES = (0.88, 0.85, 0.925)
BUILDING_SPRITE_SIMILARITY = 0.65


@cache
def shared_building_icons():
    """Return `pixel_icon_file` paths shared by more than one HomeBuilding (e.g. 工作台/防具台)."""
    counts = Counter(b.pixel_icon_file for b in HomeBuilding.all() if b.pixel_icon_file)
    return frozenset(path for path, count in counts.items() if count > 1)


class BuildingIcon:
    """
    Matcher for a building's pixel-art sprite (`HomeBuilding.pixel_icon_file`) inside 建筑管理.

    Uses a half-scale alpha-masked template pyramid with a 1px eroded opaque mask so sprites match
    cleanly even when floating bubbles hide NO.x and name text above the tile.
    """

    def __init__(self, building):
        if not building.pixel_icon_file:
            raise ValueError(f'{building} has no pixel_icon_file')
        self.building = building
        self._image = None
        self._templates = {}

    @property
    def image(self):
        if self._image is None:
            file = os.path.join(str(env.PROJECT_ROOT), self.building.pixel_icon_file)
            data = cv2.imdecode(np.fromfile(file, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
            self._image = cv2.cvtColor(data[:, :, :3], cv2.COLOR_BGR2RGB), data[:, :, 3]
        return self._image

    def template(self, scale):
        try:
            return self._templates[scale]
        except KeyError:
            pass
        rgb, alpha = self.image
        h, w = rgb.shape[:2]
        size = (max(1, round(w * scale)), max(1, round(h * scale)))
        rs = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA)
        al = cv2.resize(alpha, size, interpolation=cv2.INTER_AREA)
        mask = (al >= 250).astype(np.uint8)
        eroded = cv2.erode(mask, np.ones((3, 3), np.uint8), iterations=1)
        m = eroded if eroded.sum() >= 25 else mask
        tpl = (rs, cv2.merge([m, m, m]))
        self._templates[scale] = tpl
        return tpl

    def match(self, image, area=BUILDING_LIST):
        """
        Args:
            image (np.ndarray): Screenshot in RGB
            area (tuple[int, int, int, int]): Search region (default BUILDING_LIST)

        Returns:
            tuple[float, tuple[int, int, int, int]]: Best similarity and (x1, y1, x2, y2) box
        """
        x1, y1, x2, y2 = area
        cropped = image[y1:y2, x1:x2]
        small = cv2.resize(cropped, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        rgb0, mask0 = self.template(BUILDING_SPRITE_SCALES[0])
        s_rgb = cv2.resize(rgb0, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        s_mask = cv2.resize(mask0, (s_rgb.shape[1], s_rgb.shape[0]), interpolation=cv2.INTER_NEAREST)
        if s_rgb.shape[0] > small.shape[0] or s_rgb.shape[1] > small.shape[1] or not s_mask.any():
            return 0.0, (x1, y1, x1, y1)
        res0 = cv2.matchTemplate(small, s_rgb, cv2.TM_CCOEFF_NORMED, mask=s_mask)
        res0[~np.isfinite(res0)] = 0
        cands = []
        hh, ww = s_rgb.shape[:2]
        for _ in range(3):
            _, sim, _, (cx, cy) = cv2.minMaxLoc(res0)
            if sim < 0.3:
                break
            cands.append((cx * 2, cy * 2))
            res0[max(cy - hh // 2, 0):cy + hh // 2 + 1, max(cx - ww // 2, 0):cx + ww // 2 + 1] = 0

        best = (0.0, (x1, y1, x1, y1))
        for px, py in cands:
            for sc in BUILDING_SPRITE_SCALES:
                rgb, mask = self.template(sc)
                h, w = rgb.shape[:2]
                wx1, wy1 = max(px - 8, 0), max(py - 8, 0)
                win = cropped[wy1:py + h + 8, wx1:px + w + 8]
                if win.shape[0] < h or win.shape[1] < w or not mask.any():
                    continue
                res = cv2.matchTemplate(win, rgb, cv2.TM_CCOEFF_NORMED, mask=mask)
                res[~np.isfinite(res)] = 0
                _, sim, _, pt = cv2.minMaxLoc(res)
                if sim > best[0]:
                    bx, by = pt[0] + wx1 + x1, pt[1] + wy1 + y1
                    best = (float(sim), (bx, by, bx + w, by + h))
        return best

    def find(self, image, area=BUILDING_LIST, similarity=BUILDING_SPRITE_SIMILARITY):
        """Return ClickButton for this building's sprite on screen, or None if not found/clipped."""
        sim, where = self.match(image, area=area)
        if sim < similarity or where[3] > BUILDING_LIST[3] - 20:
            return None
        return ClickButton(where, name=f'BUILDING_{self.building.id}')


@cache
def building_icon(building):
    """Cached BuildingIcon per HomeBuilding."""
    return BuildingIcon(building)


class BuildingLayoutRecord:
    """
    Cached NO.x -> HomeBuilding.id layout on page_home_building (`config/<name>.buildings.json`).

    Lets HomeBuildingList resolve tiles whose NO.x/name text is covered by a floating production
    bubble from neighboring NO.x grid anchors, and skip buildings known unbuilt since the last full scan.
    """

    def __init__(self, file, readonly=False):
        self.file = file
        self.readonly = readonly
        data = file.load() if (not readonly and file.exists()) else {}
        self.slots = {}
        for k, v in (data.get('slots') or {}).items():
            try:
                self.slots[int(k)] = int(v)
            except (TypeError, ValueError):
                continue
        self.absent = {}
        for k, v in (data.get('absent') or {}).items():
            try:
                self.absent[int(k)] = int(v)
            except (TypeError, ValueError):
                continue
        # Game day and HomeBuilding id -> if its ribbon said 空闲中 that day, of the gathering buildings
        self.gather_day = str(data.get('gather_day') or '')
        self.gather_idle = {int(k): bool(v) for k, v in (data.get('gather_idle') or {}).items()}
        self.time = int(data.get('time', 0) or 0)
        self.scan_time = int(data.get('scan_time', 0) or 0)

    @classmethod
    def for_config(cls, config, folder=None):
        readonly = folder is None and bool(getattr(config, 'is_template_config', False))
        return cls(ConfigFile(config, 'buildings', folder=folder), readonly=readonly)

    def slots_of(self, building_id):
        """Return sorted NO.x slot indices recorded for `building_id`."""
        return sorted(no for no, bid in self.slots.items() if bid == building_id)

    def update_slots(self, mapping, now=None):
        """Merge newly observed `{slot_no: building_id}` entries."""
        if not mapping:
            return
        for no, bid in mapping.items():
            bid_int = int(bid)
            self.slots[int(no)] = bid_int
            self.absent.pop(bid_int, None)
        self.time = int(time.time() if now is None else now)

    def mark_present(self, building_id):
        """Clear any cached absence entry when `building_id` is matched on screen (e.g. via pixel sprite)."""
        self.absent.pop(int(building_id), None)

    def gatherers(self):
        """
        Returns:
            list[int]: The gathering buildings of the homestead (mines, 林果园 ...): a kibo works there, without a queue
        """
        return sorted({bid for bid in self.slots.values() if (b := HomeBuilding.find_or_none(bid)) is not None
                       and b.labor_places and not b.queues})

    def note_gatherers(self, states):
        """
        Args:
            states (dict[int, bool]): See idle_gatherers(), of a view any chore read
        """
        if not states:
            return
        if self.gather_day != server_day():
            self.gather_day, self.gather_idle = server_day(), {}
        self.gather_idle.update(states)

    def gatherers_today(self):
        """
        Returns:
            dict[int, bool]: HomeBuilding id -> if it was idle when it was last seen today
        """
        return dict(self.gather_idle) if self.gather_day == server_day() else {}

    def mark_absent(self, building_ids, now=None):
        """Record specific `building_ids` not found during a complete top-to-bottom sweep."""
        if not building_ids:
            return
        ts = int(time.time() if now is None else now)
        for bid in building_ids:
            bid_int = int(bid)
            if not self.slots_of(bid_int):
                self.absent[bid_int] = ts
        self.time = ts

    def mark_scanned(self, seen_slots, max_seen=0, now=None):
        """Record completion of a full OCR slot scan, pruning slots past `max_seen`."""
        ts = int(time.time() if now is None else now)
        self.update_slots(seen_slots, now=ts)
        if max_seen > 0:
            self.slots = {no: bid for no, bid in self.slots.items() if no <= max_seen}
        # Never mark a full slot census complete if no NO.x slots were collected (e.g. sprite-only sweep)
        if self.slots:
            self.scan_time = ts
        self.time = ts

    def known_absent(self, building_id, now=None, ttl=LAYOUT_RESCAN_TTL):
        """True if a recent full sweep proved `building_id` is not placed on the homestead."""
        ts = time.time() if now is None else now
        bid = int(building_id)
        absent_at = self.absent.get(bid, 0)
        if absent_at and (ts - absent_at) < ttl and not self.slots_of(bid):
            return True
        if not self.scan_time or not self.slots:
            return False
        return (ts - self.scan_time) < ttl and not self.slots_of(bid)

    def invalidate(self):
        self.scan_time = 0
        self.absent.clear()

    def save(self):
        if self.readonly:
            return
        data = {
            'time': self.time,
            'scan_time': self.scan_time,
            'slots': {str(k): v for k, v in sorted(self.slots.items())},
        }
        if self.absent:
            data['absent'] = {str(k): v for k, v in sorted(self.absent.items())}
        if self.gather_idle:
            data.update(gather_day=self.gather_day,
                        gather_idle={str(k): v for k, v in sorted(self.gather_idle.items())})
        self.file.save(data)


def building_tile(box):
    """
    Args:
        box (tuple): (x1, y1, x2, y2) of the name of a building in the list, "烹饪锅" under "NO.5"

    Returns:
        ClickButton: The tile of the building, drawn under its name
    """
    x1, y1 = box[:2]
    return ClickButton((x1 - 12, y1 + 42, x1 + 178, y1 + 132), name='BUILDING_TILE')


def idle_gatherers(ocr_results):
    """
    Mines, orchards and the like whose ribbon says 空闲中: they have no queue that could be empty, so nobody works
    there.

    Args:
        ocr_results (list[BoxedResult]): OCR_BUILDING_LIST.detect_and_ocr()

    Returns:
        dict[int, bool]: HomeBuilding id -> if it is idle, of the gathering buildings with name and ribbon in view
    """
    out = {}
    states = [(r.box, has_word(r.ocr_text, TILE_IDLE)) for r in ocr_results
              if has_word(r.ocr_text, TILE_IDLE) or has_word(r.ocr_text, '工作中')]
    for result in ocr_results:
        building = OCR_BUILDING_LIST._match_result(result.ocr_text, [HomeBuilding])
        if building is None or building.queues or not building.labor_places:
            continue
        x, y = result.box[:2]
        for box, idle in states:
            if TILE_STATE[0] - 10 <= box[0] - x <= TILE_STATE[2] and TILE_STATE[1] <= box[1] - y <= TILE_STATE[3]:
                out[building.id] = idle
    return out


def building_slots_from_ocr(ocr_results):
    """
    Extract `{slot_no: HomeBuilding}` and any unslotted `HomeBuilding` hits from a single
    `OCR_BUILDING_LIST.detect_and_ocr()` pass so multi-copy buildings (e.g. 3x 孵化桩) keep
    separate entries per `NO.x` slot across scroll frames.

    Args:
        ocr_results (list[BoxedResult]): Raw OCR results from `OCR_BUILDING_LIST`

    Returns:
        tuple[dict[int, HomeBuilding], list[HomeBuilding]]: (slotted, unslotted)
    """
    anchors = []
    raw_names = []
    for result in ocr_results:
        found_num = LABEL_NUMBER.match(result.ocr_text.replace(' ', ''))
        if found_num:
            anchors.append((int(found_num.group(1)), tuple(result.box[:2])))
            continue
        kw = OCR_BUILDING_LIST._match_result(result.ocr_text, [HomeBuilding])
        if kw is not None:
            raw_names.append((kw, tuple(result.box)))

    slotted = {}
    unslotted = []
    for kw, box in raw_names:
        bx, by = box[:2]
        slot_no = 0
        for num, (ax, ay) in anchors:
            if abs(bx - ax) <= 45 and 0 <= by - ay <= 45:
                slot_no = num
                break
        if not slot_no and anchors:
            # Infer NO.x from a visible grid anchor when this tile's own NO.x label was clipped/unreadable
            for ax_no, (ax, ay) in anchors:
                dcol = round((bx - ax) / LIST_COLUMN_DX)
                drow = round((by - 25 - ay) / LIST_ROW_DY)
                if (abs((bx - ax) - dcol * LIST_COLUMN_DX) <= 55
                        and abs((by - 25 - ay) - drow * LIST_ROW_DY) <= 55):
                    col = (ax_no - 1) % LIST_COLUMNS + dcol
                    row = (ax_no - 1) // LIST_COLUMNS + drow
                    if 0 <= col < LIST_COLUMNS and row >= 0:
                        slot_no = row * LIST_COLUMNS + col + 1
                        break
        if slot_no > 0:
            slotted[slot_no] = kw
        else:
            unslotted.append(kw)
    return slotted, unslotted


class HomeBuildingList(HomeUI):
    def building_scroll(self, down=True):
        """
        Drag the building list by about two rows of tiles.

        Returns:
            bool: If the list moved, False at its end

        Pages:
            in: page_home_building
        """
        return BUILDING_LIST_DRAG.drag(self, forward=down)

    def building_list_open(self):
        """
        Pages:
            in: Any
            out: page_home_building, the list anywhere: building_find() knows its way from there
        """
        page = self.ui_get_current_page()
        if page == page_home_building:
            return
        self.ui_goto(page_home_building)
        BUILDING_LIST_DRAG.wait_until_still(self)
        # A building closes to the list where it was left, from anywhere else the list opens at its top
        if page is None or set(page.links) != {page_home_building}:
            BUILDING_LIST_DRAG.offset = 0

    def building_list_enter(self):
        """
        Pages:
            in: Any
            out: page_home_building, the list at its top
        """
        self.building_list_open()
        if BUILDING_LIST_DRAG.offset != 0:
            BUILDING_LIST_DRAG.drag_to_start(self)

    def _building_label(self, area):
        """
        Args:
            area (tuple): Around the label of a tile

        Returns:
            tuple[int, HomeBuilding | None, int]: Its NO.x (0 if unread), its name, y of the number
        """
        number, name, y = 0, None, 0
        for result in Ocr(area, name='OCR_BUILDING_LABEL').detect_and_ocr(self.device.image):
            if found := LABEL_NUMBER.match(result.ocr_text.replace(' ', '')):
                number, y = int(found.group(1)), result.box[1]
            elif name is None:
                name = OCR_BUILDING_LIST._match_result(result.ocr_text, [HomeBuilding])
        return number, name, y

    def _building_anchor(self, slot):
        """
        Args:
            slot (int):

        Returns:
            int | None: y the label of a slot has, by the other NO.x in view; None if none is read
        """
        # One column of numbers tells, the whole list takes 6 s to read on a busy host
        for column in range(LIST_COLUMNS):
            x = LIST_LABEL[0] + LIST_COLUMN_DX * column
            area = (x + TILE_LABEL[0], BUILDING_LIST[1], x + TILE_LABEL[0] + 110, BUILDING_LIST[3])
            for result in Ocr(area, name='OCR_BUILDING_NUMBERS').detect_and_ocr(self.device.image):
                if found := LABEL_NUMBER.match(result.ocr_text.replace(' ', '')):
                    rows = (slot - 1) // LIST_COLUMNS - (int(found.group(1)) - 1) // LIST_COLUMNS
                    return result.box[1] + rows * LIST_ROW_PITCH
        return None

    def building_row(self, slot):
        """
        Show the row of a slot in the middle of the view, or as near to it as the ends of the list let it.

        Returns:
            bool: If it is in view

        Pages:
            in: page_home_building
            out: page_home_building
        """
        if BUILDING_LIST_DRAG.offset is None:
            return False
        y = LIST_LABEL[1] + LIST_ROW_PITCH * ((slot - 1) // LIST_COLUMNS) - BUILDING_LIST_DRAG.offset
        return BUILDING_LIST_DRAG.move(self, y - sum(TILE_LABEL_Y) // 2)

    def building_goto(self, building):
        """
        Go straight to the place a building had when the list was read: the tiles are a lattice, the layout knows its
        NO.x. The label of the tile is read before it is trusted.

        Args:
            building (HomeBuilding):

        Returns:
            ClickButton | None: Its tile, None if its place is not known or something else stands there

        Pages:
            in: page_home_building
            out: page_home_building, the tile in view
        """
        layout = self.building_layout()
        slots = layout.slots_of(building.id)
        if not slots:
            return None
        slot = slots[0]
        rows, column = (slot - 1) // LIST_COLUMNS, (slot - 1) % LIST_COLUMNS
        x = LIST_LABEL[0] + LIST_COLUMN_DX * column
        place = LIST_LABEL[1] + LIST_ROW_PITCH * rows
        for _ in range(5):
            if BUILDING_LIST_DRAG.offset is None:
                # any NO.x in view tells where the list is, the way back to its start is up to eight drags
                y_read = self._building_anchor(slot)
                if y_read is None:
                    BUILDING_LIST_DRAG.drag_to_start(self)
                else:
                    BUILDING_LIST_DRAG.offset = place - y_read
            y = place - BUILDING_LIST_DRAG.offset
            if not TILE_LABEL_Y[0] <= y <= TILE_LABEL_Y[1]:
                # to the middle of the room, so the list may stop short of it at its end
                if not BUILDING_LIST_DRAG.move(self, y - sum(TILE_LABEL_Y) // 2, near=TILE_LABEL_NEAR):
                    continue
                y = place - BUILDING_LIST_DRAG.offset
                if TILE_LABEL_Y[0] <= y <= TILE_LABEL_Y[1]:
                    continue
                # The list goes no further, so it is not where it was measured
                y_read = self._building_anchor(slot)
                if y_read is None or abs(y - y_read) <= 20:
                    return None
                BUILDING_LIST_DRAG.offset = place - y_read
                continue
            area = (x + TILE_LABEL[0], y + TILE_LABEL[1], x + TILE_LABEL[2], y + TILE_LABEL[3])
            number, name, y_read = self._building_label(area)
            if not number:
                # A bubble hides it, or the view is not where it was measured: any other NO.x in view tells
                number, y_read = slot, self._building_anchor(slot)
                if y_read is None:
                    return None
                if abs(y - y_read) > 20:
                    BUILDING_LIST_DRAG.offset += y - y_read
                    continue
            elif number != slot:
                # the view is some rows off what was measured
                BUILDING_LIST_DRAG.offset += ((number - 1) // LIST_COLUMNS - rows) * LIST_ROW_PITCH + y - y_read
                continue
            if name is not None and name != building:
                logger.info(f'NO.{slot} is {name.cn}, not {building.cn}: the homestead was rebuilt')
                layout.update_slots({slot: name.id})
                return None
            BUILDING_LIST_DRAG.offset += y - y_read
            logger.info(f'{building.cn} at NO.{slot}')
            return ClickButton((x - 12, y_read + 67, x + 178, y_read + 157), name=f'BUILDING_{building.id}')
        return None

    def building_collect(self):
        """
        Take the goods of every building at once with 一键收取, a bubble of finished goods hides the
        name of its building.

        Returns:
            bool: If anything was collected

        Pages:
            in: page_home_building
            out: page_home_building
        """
        if not self.appear(BUILDING_COLLECT):
            return False
        logger.hr('Building collect', level=2)
        # Click once: goods still in production bring the label back every few seconds.
        # The receipt comes a moment after the click, a level up popup may follow it.
        clicked = False
        collected = False
        receipt = Timer(3, count=6)
        confirm = Timer(1.5, count=3)
        for _ in self.loop(skip_first=False):
            if self.handle_home_popup():
                collected = True
                confirm.clear()
                continue
            if not self.ui_page_appear(page_home_building):
                confirm.clear()
                continue
            if not clicked:
                if not self.appear_then_click(BUILDING_COLLECT):
                    break
                clicked = True
                receipt.start()
                continue
            if not collected and not receipt.reached():
                continue
            if not confirm.started():
                confirm.start()
            if confirm.reached():
                break
        logger.attr('BuildingCollected', collected)
        return collected

    def building_names(self):
        """
        Returns:
            list[BoxedResult]: The texts of the list in view, names of buildings among them.
                A bubble of finished goods hides the name of its building.
        """
        return OCR_BUILDING_LIST.detect_and_ocr(self.device.image)

    def building_inventory(self):
        """
        Every building instance of the list, read from its top to its end.
        Duplicate buildings (e.g. 3x 孵化桩, 2x 熔炉) are tracked per NO.x slot so each copy is counted.

        Returns:
            list[HomeBuilding]: One entry per placed building instance

        Pages:
            in: Any
            out: page_home_building, the list anywhere
        """
        self.building_list_enter()
        # a bubble of finished goods hides the name of its building
        self.building_collect()
        layout = self.building_layout()
        by_slot = {}
        fallback = {}

        idle = {}

        def read():
            results = OCR_BUILDING_LIST.detect_and_ocr(self.device.image)
            states = idle_gatherers(results)
            idle.update(states)
            layout.note_gatherers(states)
            slotted, unslotted = building_slots_from_ocr(results)
            by_slot.update(slotted)
            for building in unslotted:
                fallback[building.id] = building
            # on to the end of the list
            return None

        BUILDING_LIST_DRAG.insight(self, find=read)
        if by_slot:
            known = {slot: ident for slot, ident in layout.slots.items() if HomeBuilding.find_or_none(ident)}
            end = max(by_slot)
            if max(known, default=0) > end:
                # a drag that did not take ends the scan early (12-22 04:08: 22 of 31 buildings, the last two mines
                # missing). The list read to the same end twice is that short: buildings after it were taken down
                logger.info(f'Buildings not in view, read again: {sorted(set(known) - set(by_slot))}')
                self.building_list_enter()
                first, by_slot_first = end, dict(by_slot)
                by_slot.clear()
                BUILDING_LIST_DRAG.insight(self, find=read)
                again = max(by_slot, default=0)
                by_slot.update({slot: b for slot, b in by_slot_first.items() if slot not in by_slot})
                end = max(first, again)
                gone = first == again
            else:
                gone = True
                # Read past, a name was not: another look at their rows only, from the end back
                for slot in sorted(set(known) - set(by_slot), reverse=True):
                    if slot not in by_slot and self.building_row(slot):
                        read()
            layout.mark_scanned({slot: b.id for slot, b in by_slot.items()}, max_seen=end if gone else 0)
            layout.save()
            by_slot.update({slot: HomeBuilding.find(ident) for slot, ident in layout.slots.items()
                            if slot not in by_slot and slot in known})
        slotted_ids = {b.id for b in by_slot.values()}
        buildings = [by_slot[slot] for slot in sorted(by_slot)] + [
            b for bid, b in fallback.items() if bid not in slotted_ids
        ]
        self.building_idle = [HomeBuilding.find(ident) for ident, state in idle.items() if state]
        logger.attr('Buildings', [b.cn for b in buildings])
        return buildings

    def building_gatherers(self):
        """
        The ribbons of the gathering buildings today. Only the ones no chore passed yet are looked for, down the list
        once and no further than the last of them.

        Returns:
            dict[int, bool]: HomeBuilding id -> if it was idle

        Pages:
            in: Any
            out: page_home_building if it had to look, else unchanged
        """
        layout = self.building_layout()
        wanted = set(layout.gatherers())
        if wanted - set(layout.gatherers_today()) or not wanted:
            self.building_list_enter()
            # a bubble of finished goods hides the name of its building
            self.building_collect()

            def read():
                layout.note_gatherers(idle_gatherers(OCR_BUILDING_LIST.detect_and_ocr(self.device.image)))
                return True if wanted and not wanted - set(layout.gatherers_today()) else None

            BUILDING_LIST_DRAG.insight(self, find=read)
            layout.save()
        out = layout.gatherers_today()
        logger.attr('Gatherers', {HomeBuilding.find(k).cn: 'idle' if v else 'works' for k, v in out.items()})
        return out

    # The gathering buildings the last building_inventory() saw idle
    building_idle = ()
    _building_layout = None

    def building_layout(self):
        """Session-cached BuildingLayoutRecord for the current config."""
        if self._building_layout is None:
            self._building_layout = BuildingLayoutRecord.for_config(self.config)
        return self._building_layout

    def building_match_sprite(self, building):
        """
        Match a single building by its pixel-art sprite (disambiguating shared sprites via small label OCR).

        Returns:
            ClickButton | None: Tile/sprite button if matched unambiguously, else None
        """
        if not building.pixel_icon_file:
            return None
        button = building_icon(building).find(self.device.image)
        if button is None:
            return None
        if building.pixel_icon_file not in shared_building_icons():
            return button
        # Shared sprite (e.g. 工作台 vs 防具台): confirm via tight cropped OCR above the sprite
        sx1, sy1, sx2, _ = button.area
        label_area = (
            max(sx1 - 60, BUILDING_LIST[0]),
            max(sy1 - 95, BUILDING_LIST[1]),
            min(sx2 + 20, BUILDING_LIST[2]),
            sy1,
        )
        if label_area[2] > label_area[0] and label_area[3] > label_area[1]:
            hits = Ocr(label_area, name='OCR_BUILDING_LABEL').matched_ocr(self.device.image, [HomeBuilding])
            for hit in hits:
                if hit.matched_keyword.id == building.id:
                    return building_tile(hit.box)
            if hits:
                return None
        return None

    def building_view_scan(self, targets=None, layout=None, ocr_fallback=False):
        """
        Inspect the current page_home_building viewport via pixel sprites first, falling back to
        single-pass OCR + NO.x grid anchor resolution when needed.

        Args:
            targets (list[HomeBuilding] | None): Buildings sought in this view (None matches all)
            layout (BuildingLayoutRecord | None): Layout cache override
            ocr_fallback (bool): Force OCR + NO.x anchor scan when unique sprites did not match

        Returns:
            tuple[list[tuple[HomeBuilding, ClickButton, int]], list[tuple[int, tuple[int, int]]]]:
                ([(building, tile_button, slot_no), ...] sorted by slot/position, visible NO.x anchors)
        """
        if layout is None:
            layout = self.building_layout()

        sprite_hits = []
        sprite_hit_ids = set()
        if targets is not None:
            shared = shared_building_icons()
            for b in targets:
                if b.pixel_icon_file:
                    btn = self.building_match_sprite(b)
                    if btn is not None:
                        layout.mark_present(b.id)
                        sprite_hits.append((b, btn, 0))
                        sprite_hit_ids.add(b.id)
            if len(sprite_hits) == len(targets):
                sprite_hits.sort(key=lambda item: (item[1].area[1] // 120, item[1].area[0]))
                return sprite_hits, []
            all_unique_prod = all(
                b.pixel_icon_file and b.pixel_icon_file not in shared and b.production_group
                for b in targets
            )
            # the JP sprites score lower on some buildings (the forge 0.62 against 0.65), a building not found by its
            # sprite is looked for by its name there
            sprites_trusted = game_lang() != 'jp'
            if all_unique_prod and (
                sprite_hits or (
                    sprites_trusted and not ocr_fallback and not any(layout.slots_of(b.id) for b in targets))
            ):
                sprite_hits.sort(key=lambda item: (item[1].area[1] // 120, item[1].area[0]))
                return sprite_hits, []

        ocr_results = OCR_BUILDING_LIST.detect_and_ocr(self.device.image)
        # the daily look at the mines costs nothing when another chore passes them, see HomeLabour.labour_watch()
        layout.note_gatherers(idle_gatherers(ocr_results))

        anchors = []
        raw_names = []
        for result in ocr_results:
            found_num = LABEL_NUMBER.match(result.ocr_text.replace(' ', ''))
            if found_num:
                anchors.append((int(found_num.group(1)), tuple(result.box[:2])))
                continue
            kw = OCR_BUILDING_LIST._match_result(result.ocr_text, [HomeBuilding])
            if kw is not None:
                raw_names.append((kw, tuple(result.box)))

        seen_slots = {}
        matched = []
        matched_ids = set()
        for kw, box in raw_names:
            tile = building_tile(box)
            if tile.area[3] > BUILDING_LIST[3]:
                continue
            slot_no = 0
            bx, by = box[:2]
            for num, (ax, ay) in anchors:
                if abs(bx - ax) <= 45 and 0 <= by - ay <= 45:
                    slot_no = num
                    seen_slots[num] = kw.id
                    break
            matched.append((kw, tile, slot_no))
            matched_ids.add(kw.id)

        if seen_slots:
            layout.update_slots(seen_slots)

        if targets is not None:
            target_by_id = {b.id: b for b in targets}
            wanted = list(sprite_hits)
            wanted_ids = set(sprite_hit_ids)
            for item in matched:
                if item[0].id in target_by_id and item[0].id not in wanted_ids:
                    wanted.append(item)
                    wanted_ids.add(item[0].id)
            # Anchor fallback for targets hidden by a bubble (text unreadable in OCR)
            if anchors:
                ax_no, (ax, ay) = anchors[0]
                for b in targets:
                    if b.id in wanted_ids or b.id in matched_ids:
                        continue
                    for slot_no in list(layout.slots_of(b.id)):
                        dcol = (slot_no - 1) % LIST_COLUMNS - (ax_no - 1) % LIST_COLUMNS
                        drow = (slot_no - 1) // LIST_COLUMNS - (ax_no - 1) // LIST_COLUMNS
                        nx = ax + dcol * LIST_COLUMN_DX
                        ny = ay + drow * LIST_ROW_DY
                        tile = ClickButton((nx - 12, ny + 67, nx + 178, ny + 157), name='BUILDING_TILE')
                        if (ny < BUILDING_LIST[1] or tile.area[3] > BUILDING_LIST[3]
                                or tile.area[0] < BUILDING_LIST[0] or tile.area[2] > BUILDING_LIST[2]):
                            continue
                        # If a different readable building is at that exact grid slot, layout shifted
                        conflict = any(
                            other.id != b.id
                            and abs(t.area[0] - tile.area[0]) <= 30
                            and abs(t.area[1] - tile.area[1]) <= 30
                            for other, t, _ in matched
                        )
                        if conflict:
                            layout.slots.pop(slot_no, None)
                            continue
                        logger.info(f'Resolved bubbled {b.cn} at NO.{slot_no} from anchor NO.{ax_no}')
                        wanted.append((b, tile, slot_no))
                        wanted_ids.add(b.id)
                        break
            wanted.sort(key=lambda item: (item[2] or 999, item[1].area[1], item[1].area[0]))
            return wanted, anchors

        matched.sort(key=lambda item: (item[2] or 999, item[1].area[1], item[1].area[0]))
        return matched, anchors

    def building_find(self, building):
        """
        Go to the tile of a building: straight to its place, or if that is not known down the list from its top until
        it shows (via text match or NO.x anchor cache).

        Args:
            building (HomeBuilding):

        Returns:
            ClickButton | None: Its tile, None if it is not in the list or hidden without cache

        Pages:
            in: page_home_building
            out: page_home_building, the tile in view
        """
        tile = self.building_goto(building)
        if tile is not None:
            return tile
        layout = self.building_layout()

        def find(ocr_fallback):
            found, _ = self.building_view_scan(targets=[building], layout=layout, ocr_fallback=ocr_fallback)
            return found[0][1] if found else None

        def sweep(ocr_fallback):
            # step down a drag at a time
            tile = find(ocr_fallback)
            for _ in range(20):
                if tile is not None:
                    break
                if not self.building_scroll(down=True):
                    break
                tile = find(ocr_fallback)
            return tile

        if BUILDING_LIST_DRAG.offset != 0:
            tile = find(False)
            if tile is None:
                BUILDING_LIST_DRAG.drag_to_start(self)
        if tile is None:
            tile = sweep(False)
        if tile is None:
            # a sprite that scores under the threshold (锻造铺 0.62 against 0.65 since the 12-17 update, live
            # 2026-12-21) is read by its name; the slot it is found at makes the next scans read names at once
            logger.info(f'No sprite of {building.cn}, read the names of the list')
            BUILDING_LIST_DRAG.drag_to_start(self)
            tile = sweep(True)
        layout.save()
        if tile is None:
            logger.info(f'No tile of {building.cn} in the building list')
        return tile
