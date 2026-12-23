"""
What stands before a run of a training sim: which endings were reached (追忆), the direction of the next run and the
supporters it starts with.
"""
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

import cv2
import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.popup.asset import POPUP_CONFIRM
from assets.event.sim.asset import SIM_HELPER_FREE, SIM_START_CONFIRM, SIM_TEAM_CLOSE
from module.base.button import ClickButton, get_button
from module.ocr.ocr import Ocr, area_offset
from tasks.event.sim.reward import SimReward

# The arrow of 缘起 / 启程 on the page of the event
SIM_HUB_START = {
    60001: ClickButton((936, 464, 960, 488), name='SIM_HUB_START'),
    60002: ClickButton((936, 516, 960, 540), name='SIM_HUB_START'),
}
SIM_HUB_MEMORY = ClickButton((1200, 640, 1236, 664), name='SIM_HUB_MEMORY')
# 追忆 shows the name of an ending below its picture once it was reached, two rows of them with these centers
OCR_SIM_MEMORY = (Ocr((180, 335, 1110, 375), name='OCR_SIM_MEMORY'), Ocr((330, 612, 950, 690), name='OCR_SIM_MEMORY'))
SIM_MEMORY_X = ((305, 638, 975), (470, 802))
# The directions are five strips. The one that was tapped opens to the right, those before it move to the left
SIM_DIRECTION_X = (532, 690, 848, 1005, 1165)
SIM_DIRECTION_STEP = 157
SIM_DIRECTION_LEFT = 116
# 确定 of the first direction, those of the others follow in the same steps
SIM_CONFIRM_X = 525
SIM_CONFIRM_AREA = (190, 545, 1200, 680)
# 初始助阵伙伴(2/5) and x of 队伍编成 of the first direction. The row stands higher once there is a hard mode above it
OCR_SIM_TEAM_COUNT = (300, 128, 462, 192)
SIM_TEAM_OPEN = (506, 550)
# The supporters to choose from: a picture at the left, the effect, and a button below it unless it is a fixed one
SIM_TEAM_AREA = (740, 128, 1222, 622)
SIM_TEAM_TEXT = (835, 1218)
# x of the pictures, and from the middle of the first line of the effect to the part above the name
SIM_HELPER_X = {60001: (862, 910), 60002: (758, 816)}
SIM_HELPER_FACE = {60001: (-8, 26), 60002: (-4, 34)}
# An effect has six lines at most
SIM_HELPER_TEXT = 200
SIM_TEAM_NEXT = ((985, 600), (985, 290))
SIM_TEAM_BACK = ((985, 290), (985, 600))
# Ten supporters are about ten views
SIM_TEAM_VIEWS = 30


@dataclass
class SimHelper:
    """A supporter that can be chosen"""
    text: str
    # Its picture, which tells it in the next views
    face: np.ndarray = None

    def raises(self, attr):
        """
        Args:
            attr (dict | None): Names of the attribute the run needs

        Returns:
            bool: If it gives a point more of it at each training, worth 3 % where all give 4 to 10 %
        """
        return bool(attr) and any(attr[lang] in self.text for lang in ('cn', 'jp'))


def parse_helper(results):
    """
    Args:
        results (list): OCR results above the button of a supporter

    Returns:
        tuple[str, float] | None: Its effect and the middle of its first line, None if that is not on the screen
    """
    rows = sorted(results, key=lambda r: r.center[1])
    first = [i for i, row in enumerate(rows) if re.search(r'\d\s*[%％]', row.ocr_text)]
    if not first:
        return None
    rows = rows[first[-1]:]
    return ''.join(row.ocr_text for row in rows), rows[0].center[1]


class SimStart(SimReward):
    # Supporters whose effect was read, for all runs: event id -> list[SimHelper]
    sim_helpers_seen = {}

    def sim_read_memories(self, count):
        """
        Args:
            count (int): Endings reached, as the page of the sim says

        Returns:
            set[int]: Their ids

        Pages:
            in: page of the sim
            out: page of the sim
        """
        if not count:
            return set()
        if count >= len(self.sim.ends):
            return set(self.sim.ends)
        self.sim_hub_open(SIM_HUB_MEMORY)
        found = set()
        # The pictures come in after the page
        for _ in self.loop(timeout=10):
            found = self.sim_memories_shown()
            if len(found) >= count:
                break
        else:
            logger.warning(f'Read {len(found)} of {count} endings')
        logger.attr('SimEndings', sorted(found))
        self.sim_hub_back()
        return found

    def sim_memories_shown(self):
        """
        Returns:
            set[int]: Endings with their name on the page. Which one it is tells the place, a name of two characters
                is easily misread
        """
        ends, found = sorted(self.sim.ends), set()
        for row, (ocr, places) in enumerate(zip(OCR_SIM_MEMORY, SIM_MEMORY_X)):
            for result in ocr.detect_and_ocr(self.device.image):
                # The ornament below a name is read as latin letters
                if len(re.sub(r'[\W\d_a-zA-Z]', '', result.ocr_text)) < 2:
                    continue
                index = min(range(len(places)), key=lambda i: abs(places[i] - result.center[0]))
                found.add(ends[index + row * len(SIM_MEMORY_X[0])])
        return found

    def sim_direction_open(self):
        """
        Returns:
            tuple[int, ClickButton] | None: The direction that is open and its 确定, None if none is
        """
        found = get_button(SIM_START_CONFIRM).match_multi(self.device.image, search=SIM_CONFIRM_AREA)
        if not found:
            return None
        # The left end of it is not unlike the right one
        x1, y1, x2, y2 = max(b.area for b in found)
        index = round(((x1 + x2) / 2 - SIM_CONFIRM_X) / SIM_DIRECTION_STEP)
        # The ornament is at the right end of the button
        return index, ClickButton((x1 - 140, y1 + 4, x1 - 20, y2 - 4), name='SIM_START_CONFIRM')

    def sim_start(self, end):
        """
        Args:
            end (int): Ending to play for

        Returns:
            bool: If a run began

        Pages:
            in: page of the sim without a run in progress
            out: any page of the run, or page of the sim
        """
        logger.hr(f'Sim start {self.sim.ends[end]["name"]["cn"]}', level=2)
        ends = sorted(self.sim.ends)
        wanted = ends.index(end)
        filled = started = False
        settled = Timer(1.5, count=3).start()
        for _ in self.loop(timeout=150):
            page = self.sim_page()
            if page not in ('', 'hub', 'team'):
                return True
            if self.handle_sim_guide():
                settled.reset()
                continue
            if self.appear(POPUP_CONFIRM):
                # Nothing of a start asks a question as far as is known
                logger.warning('The start of a run asks something, leave it')
                self.sim_question()
                self.handle_popup_cancel()
                started = False
                continue
            if page == 'hub':
                settled.reset()
                if not started:
                    self.click_interval(self.sim_layout(SIM_HUB_START), interval=5)
                continue
            if page == 'team':
                self.sim_pick_team(self.sim.goal(end), places=self.sim.starts[str(end)]['extra'])
                filled = True
                settled.reset()
                continue
            opened = self.sim_direction_open()
            if opened is None:
                if not started and settled.reached():
                    self.click_interval(self.sim_direction_button(wanted), interval=4)
                continue
            index, confirm = opened
            if index != wanted:
                self.click_interval(self.sim_direction_button(wanted, index), interval=4)
                continue
            if not filled:
                row = self.sim_team_row(index)
                if row is None:
                    continue
                filled, button = row
                if not filled:
                    self.click_interval(button, interval=4)
                    continue
            if self.click_interval(confirm, interval=8):
                started = True
        logger.warning('The run did not start')
        return False

    @staticmethod
    def sim_direction_button(index, opened=None):
        """
        Args:
            index (int): Direction to tap
            opened (int | None): The one that is open
        """
        x = SIM_DIRECTION_X[index]
        if opened is not None and index < opened:
            x = SIM_DIRECTION_LEFT + index * SIM_DIRECTION_STEP
        return ClickButton((x - 20, 320, x + 20, 350), name=f'SIM_DIRECTION_{index + 1}')

    def sim_team_row(self, index):
        """
        Args:
            index (int): Direction that is open

        Returns:
            tuple[bool, ClickButton] | None: If the first team has no place left, 初始助阵伙伴(5/5), and 队伍编成
        """
        x = index * SIM_DIRECTION_STEP
        ocr = Ocr(area_offset(OCR_SIM_TEAM_COUNT, (x, 0)), name='OCR_SIM_TEAM_COUNT')
        for row in ocr.detect_and_ocr(self.device.image):
            if m := re.search(r'(\d)\s*/\s*(\d)', row.ocr_text):
                y, (left, right) = int(row.center[1]), SIM_TEAM_OPEN
                return m[1] == m[2], ClickButton((left + x, y - 6, right + x, y + 6), name='SIM_TEAM_OPEN')
        return None

    def sim_helpers(self):
        """
        Returns:
            list[tuple[SimHelper, ClickButton]]: Supporters on the screen that can be chosen, with their button
        """
        image = self.device.image
        left, right = self.sim_layout(SIM_HELPER_X)
        up, low = self.sim_layout(SIM_HELPER_FACE)
        column = image[SIM_TEAM_AREA[1]:SIM_TEAM_AREA[3], left:right]
        seen, known = self.sim_helpers_seen.setdefault(self.sim.id, []), []
        for helper in seen:
            _, score, _, (_, y) = cv2.minMaxLoc(cv2.matchTemplate(column, helper.face, cv2.TM_CCOEFF_NORMED))
            if score > 0.9:
                known.append((SIM_TEAM_AREA[1] + y, helper))
        out, top = [], SIM_TEAM_AREA[1]
        buttons = get_button(SIM_HELPER_FREE).match_multi(image, search=SIM_TEAM_AREA)
        for button in sorted(buttons, key=lambda b: b.area[1]):
            x, y = button.area[0], button.area[1]
            above = [(face, h) for face, h in known if max(top, y - SIM_HELPER_TEXT) <= face < y]
            # One that was chosen has no button here, so the nearest
            helper = max(above, key=lambda row: row[0])[1] if above else None
            if helper is None:
                area = (SIM_TEAM_TEXT[0], max(top, y - SIM_HELPER_TEXT), SIM_TEAM_TEXT[1], y - 2)
                found = parse_helper(Ocr(area, name='OCR_SIM_HELPER').detect_and_ocr(image)) if y - top > 60 else None
                if found and int(found[1]) + up >= SIM_TEAM_AREA[1]:
                    text, line = found[0], int(found[1])
                    face = image[line + up:line + low, left:right].copy()
                    helper = next((h for h in seen if SequenceMatcher(None, h.text, text).ratio() > 0.9), None)
                    if helper is None:
                        helper = SimHelper(text, face)
                        seen.append(helper)
                    # Something was in front of its picture before
                    helper.face = face
            if helper is not None:
                out.append((helper, ClickButton((x - 70, y + 6, x - 20, y + 16), name='SIM_HELPER')))
            top = button.area[3]
        return out

    def sim_team_settle(self):
        """
        Waits until the list stands still. The page behind it never does, so only the pictures are compared.
        """
        x1, x2 = self.sim_layout(SIM_HELPER_X)
        last = None
        for _ in self.loop(timeout=4):
            faces = self.device.image[SIM_TEAM_AREA[1]:SIM_TEAM_AREA[3], x1:x2].astype(np.int16)
            if last is not None and np.abs(faces - last).mean() < 2.5:
                return faces
            last = faces
        return last

    def sim_team_views(self, drag, until):
        """
        Args:
            drag (tuple): To the next view
            until (callable): Works on a view, True ends it

        Returns:
            bool: If it ended before the end of the list
        """
        still, before = 0, self.sim_team_settle()
        for _ in range(SIM_TEAM_VIEWS):
            if until():
                return True
            self.device.drag(*drag, name='SIM_TEAM_DRAG')
            faces = self.sim_team_settle()
            # A drag that got lost looks like the end
            still = still + 1 if np.abs(faces - before).mean() < 6 else 0
            if still >= 2:
                break
            before = faces
        return False

    def sim_pick_team(self, goal, places):
        """
        Fills the first team with the supporters that help the ending most.

        Args:
            goal (tuple[int, int] | None): Attribute of the ending
            places (int): Supporters this direction may add

        Pages:
            in: list of supporters
            out: page of the directions
        """
        attr = self.sim.attr_names[goal[0]] if goal else None
        left = places

        def choose(best):
            nonlocal left
            for helper, button in self.sim_helpers():
                if left and (not best or helper.raises(attr)):
                    logger.info(f'Supporter: {helper.text}')
                    self.device.click(button)
                    left -= 1
                    # Its button turns white
                    self.sim_team_settle()

        def onward():
            # Those that raise the attribute at every training are few and the best
            choose(best=True)
            # Those to unlock or to meet first come last, without a button
            free = bool(get_button(SIM_HELPER_FREE).match_multi(self.device.image, search=SIM_TEAM_AREA))
            seen.append(free)
            return not left or any(seen) and not free

        def back():
            choose(best=False)
            return not left

        seen = []
        self.sim_team_views(SIM_TEAM_NEXT, onward)
        self.device.click_record_clear()
        # The others are within 2 % of each other, so the next ones do
        if left:
            self.sim_team_views(SIM_TEAM_BACK, back)
        self.device.click_record_clear()
        for _ in self.loop(timeout=10):
            if not self.appear(SIM_TEAM_CLOSE):
                break
            self.appear_then_click(SIM_TEAM_CLOSE, interval=2)
