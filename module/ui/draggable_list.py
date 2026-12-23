"""
Lists moved by dragging them, without a scrollbar to read (SRC module/ui/draggable_list.py).
A list with a scrollbar is a Scroll (module/ui/scroll.py).

    EVENT_TAB_LIST = DragList('EVENT_TAB_LIST', area=(20, 100, 300, 600))
    EVENT_TAB_LIST.drag(self)                              # True if the list moved, False at its end
    tab = EVENT_TAB_LIST.insight(self, find=self.tab_new)  # drags on until find() returns something
    EVENT_TAB_LIST.drag_to_start(self)                     # back to the start of the list
"""
import cv2
import numpy as np

from alasio.base.timer import Timer
from alasio.logger import logger

from module.base.base import match_image
from module.base.button import ClickButton, get_button
from module.device.control import random_rectangle_vector

REVERSE = {'up': 'down', 'down': 'up', 'left': 'right', 'right': 'left'}

# Share of the edges that are still in their place
EDGES_STILL = 0.9
# Fewer edge pixels than this say nothing
EDGES_MIN = 500


def is_still(image, before):
    """
    Whether the content of a list is where it was. What shines through between the rows may change meanwhile (the 3D
    scene behind a translucent panel, a light running over a card), so the strong edges are compared: text, icons and
    frames. On real lists 0.95 and more of them stay under a changing light, a list moved by 2 px keeps 0.84 at most.

    For two frames a moment apart. Not for the frames before and after a drag: rows look alike, a list moved by whole
    rows keeps up to 0.945 (the recipes of a panel, 298 px), so this can not tell whether a drag moved it.

    Args:
        image (np.ndarray):
        before (np.ndarray): Of the same size

    Returns:
        bool:
    """
    edges, edges_before = (cv2.Canny(cv2.cvtColor(i, cv2.COLOR_RGB2GRAY), 100, 200) for i in (image, before))
    count = cv2.countNonZero(edges_before)
    if count < EDGES_MIN:
        return match_image(image, before)
    # A pixel of tolerance for the video of the cloud game
    near = cv2.dilate(edges, np.ones((3, 3), dtype=np.uint8))
    return cv2.countNonZero(cv2.bitwise_and(edges_before, near)) >= count * EDGES_STILL


class DragList:
    """
    A list of rows, cards or cells that is moved by dragging it (SRC module/ui/draggable_list.py:15 DraggableList).
    SRC's list knows its rows as keywords in their order; this one only sees whether a drag moved the list,
    what is in it is up to the `find` of the caller.

    A drag holds still before the finger lifts (Control.drag), so the list does not fling: it moves as far as the
    finger did. After a drag the list is read once it stands still.
    """
    # A drag is a random 65 % to 85 % of the height (width) of the list, SRC draggable_list.py:24
    drag_vector = (0.65, 0.85)
    # The list before and after a drag at least this similar did not move
    moved_similarity = 0.95

    def __init__(self, name, area, direction='down', drag_vector=None, drag_area=None):
        """
        Args:
            name (str):
            area (tuple | Asset | Button): The list on screen, (x1, y1, x2, y2). What is compared before and after a
                drag, and where the finger goes if there is no drag_area
            direction (str): Where the list goes on to: 'down' for the rows below, 'up', 'right' for the cells
                to the right, 'left'
            drag_vector (tuple[float, float]): Length of a drag as a fraction of the height (width) of the list,
                default `DragList.drag_vector`. Shorter to keep the rows of one view in the next
            drag_area (tuple): Where the finger goes, for lists that do not move from anywhere: e.g. between two
                columns of cards, where a drag that starts on a card does not move the list
        """
        if isinstance(area, (tuple, list)):
            area = tuple(int(v) for v in area)
        else:
            area = tuple(get_button(area).area)
        if direction not in REVERSE:
            raise ValueError(f'Unknown direction of {name}: {direction}')
        self.name = name
        self.area = area
        self.button = ClickButton(area, name=name)
        self.direction = direction
        if drag_vector is not None:
            self.drag_vector = drag_vector
        self.drag_area = tuple(drag_area) if drag_area is not None else area

    def __str__(self):
        return f'DragList({self.name})'

    __repr__ = __str__

    def __eq__(self, other):
        return str(self) == str(other)

    def __hash__(self):
        return hash(self.name)

    def drag_points(self, forward=True):
        """
        Args:
            forward (bool): True to show what comes after the view, False what comes before it

        Returns:
            tuple[tuple[int, int], tuple[int, int]]: Start and end of a drag
        """
        vector = np.random.uniform(*self.drag_vector)
        width, height = self.area[2] - self.area[0], self.area[3] - self.area[1]
        direction = self.direction if forward else REVERSE[self.direction]
        # The finger goes the other way than the view: up to see the rows below
        if direction == 'down':
            vector = (0, -vector * height)
        elif direction == 'up':
            vector = (0, vector * height)
        elif direction == 'right':
            vector = (-vector * width, 0)
        else:
            vector = (vector * width, 0)
        return random_rectangle_vector(vector, self.drag_area)

    def drag(self, main, forward=True):
        """
        Drag the list once and wait until it stands still (SRC draggable_list.py:114 drag_page).

        A drag that moved the list leaves the click record: it was no click repeated on a stuck screen,
        and a long list takes more drags than GameTooManyClickError allows. One that did not move stays in it.

        Args:
            main (ModuleBase):
            forward (bool): True to show what comes after the view, False what comes before it

        Returns:
            bool: If the list moved, False at its end
        """
        before = main.image_crop(self.area)
        p1, p2 = self.drag_points(forward)
        name = f'{self.name}_DRAG'
        main.device.drag(p1, p2, name=name)
        self.wait_still(main)
        after = main.image_crop(self.area)
        moved = not match_image(after, before, similarity=self.moved_similarity)
        logger.attr(self.name, 'moved' if moved else 'not moved')
        if moved:
            main.device.click_record_remove(name)
        return moved

    def wait_still(self, main):
        """
        Wait until the list stands still, at most 6 s: 闪亮奇珍 glides on for 2 s after a drag (live 12-22), for 3 s
        with a screenshot every 0.7 s to 1.4 s on a busy host (recorded 12-23)
        """
        before = main.image_crop(self.area)
        still = Timer(0.3, count=1).start()
        for _ in main.loop(timeout=Timer(6, count=5), skip_first=False):
            image = main.image_crop(self.area)
            if not is_still(image, before):
                before = image
                still.reset()
            elif still.reached():
                return
        logger.warning(f'{self} does not stand still')

    def insight(self, main, find, forward=True, skip_first_screenshot=True):
        """
        Drag the list on until `find()` returns something (SRC draggable_list.py:157 insight_row): look, drag,
        wait until it stands still, look again; the list ended once two consecutive drags stop moving it.
        Skips re-running `find()` on an unchanged view when `drag()` returns False.

        Args:
            main (ModuleBase):
            find (callable): Reads the current screenshot, returns what it looks for, or None
            forward (bool): True to go on towards the end of the list, False back towards its start
            skip_first_screenshot (bool):

        Returns:
            What find() returned, None if the list ended without it. The list stays where it was found.
        """
        logger.info(f'Insight {self}, forward={forward}')
        end = Timer(0.5, count=1)
        moved = True
        for _ in main.loop(skip_first=skip_first_screenshot):
            if moved:
                found = find()
                if found is not None:
                    return found
            moved = self.drag(main, forward=forward)
            if moved:
                end.clear()
            elif end.start().reached():
                logger.info(f'{self} ended without a find')
                return None

    def drag_to_start(self, main, skip_first_screenshot=True):
        """
        Drag the list back to its start, the view a page opens with.

        Args:
            main (ModuleBase):
            skip_first_screenshot (bool):
        """
        logger.info(f'{self} drag to start')
        self.insight(main, find=lambda: None, forward=False, skip_first_screenshot=skip_first_screenshot)
