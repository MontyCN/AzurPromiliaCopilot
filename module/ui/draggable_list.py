"""
Lists moved by dragging them, without a scrollbar to read (SRC module/ui/draggable_list.py).
A list with a scrollbar is a Scroll (module/ui/scroll.py).

    EVENT_TAB_LIST = DragList('EVENT_TAB_LIST', area=(20, 100, 300, 600))
    EVENT_TAB_LIST.drag(self)                              # True if the list moved, False at its end
    tab = EVENT_TAB_LIST.insight(self, find=self.tab_new)  # drags on until find() returns something
    EVENT_TAB_LIST.drag_to_start(self)                     # back to the start of the list
"""
import numpy as np

from alasio.base.timer import Timer
from alasio.logger import logger

from module.base.button import ClickButton, get_button
from module.device.control import random_rectangle_vector
from module.exception import GameStuckError

# px, a finger that goes less is a tap for some lists
MOVE_MIN = 40
REVERSE = {'up': 'down', 'down': 'up', 'left': 'right', 'right': 'left'}
# A list creeps on for 1.5 to 2.4 s after the finger lifts (live 2026-12-23, 建筑管理: 17, 5, 1 px from look to look).
# It counts as still once two looks are this close, what is left of the way is less than that
VIEW_STILL_PX = 6
# Drags of one call that open a card before it goes on as a drag without effect
DRAG_TAPS = 3
# How alike the edges of two views are at the right distance. Frames of the lists of the script, CN and JP: 0.58 and
# more at one place, minutes apart and with buildings at work in the picture, 0.14 and less at another place unless some
# whole rows away
VIEW_SIMILARITY = 0.4
# Mean height of the edges, lists of the script have 3.8 and more. Under it is an empty list and the noise of the video
VIEW_PLAIN = 1.5
# A list of whole rows is as alike one row off, more so if the views share little after a long drag (建筑管理,
# 2026-12-23: 0.58 where it stood after 429 px, 0.54 at 173): of places this close the one nearest to the way of the
# finger counts. A list stopped by its end is 0.2 and more ahead of the place one row on
VIEW_CLOSE = 0.06
VIEW_PEAK_PX = 20
# What two views share has to be this long to tell how far a drag moved the list
VIEW_SHIFT_OVERLAP = 40


def view_edges(image, vertical=True):
    """
    Returns:
        np.ndarray: Edges of a view along the way it moves, thinned out across it
    """
    image = image[..., 1] if vertical else image[..., 1].T
    columns = image.shape[1] // 8
    image = image[:, :columns * 8].reshape(image.shape[0], columns, 8).mean(axis=2, dtype=np.float32)
    return np.diff(image, axis=0)


def view_shift(before, after, distances, vertical=True, finger=None):
    """
    How far a list moved, from what two views of it show. Rows of one height look alike and pictures play in some of
    them: the whole of what the views share is compared, at every distance it can have moved.

    Args:
        before (np.ndarray): Crop of the list, RGB
        after (np.ndarray): The same crop of a later screenshot
        distances (iterable[int]): px to try, positive if the picture went up (to the left)
        vertical (bool): If the list moves up and down
        finger (int): The way of the finger, on the scale of `distances`: what tells one row from the next. None if no
            finger moved the list

    Returns:
        int | None: px the picture went up (to the left), negative if down (to the right), None if the views share
            nothing at any of the distances
    """
    before, after = view_edges(before, vertical), view_edges(after, vertical)
    length = len(before)
    scores = []
    for distance in distances:
        if length - abs(distance) < VIEW_SHIFT_OVERLAP and distance:
            continue
        if distance >= 0:
            a, b = before[distance:], after[:length - distance]
        else:
            a, b = before[:length + distance], after[-distance:]
        power = np.sqrt(np.vdot(a, a) * np.vdot(b, b))
        # Two plain views are the same
        score = np.vdot(a, b) / power if power > VIEW_PLAIN ** 2 * a.size else float(distance == 0)
        if score > VIEW_SIMILARITY:
            scores.append((score, distance))
    if not scores:
        return None
    best, shift = max(scores, key=lambda s: s[0])
    if finger is not None:
        _, near = min((s for s in scores if s[0] >= best - VIEW_CLOSE), key=lambda s: abs(s[1] - finger))
        # The top of that place, not the edge of it
        _, shift = max((s for s in scores if abs(s[1] - near) <= VIEW_PEAK_PX), key=lambda s: s[0])
    return shift


class DragList:
    """
    A list of rows, cards or cells that is moved by dragging it (SRC module/ui/draggable_list.py:15 DraggableList).
    SRC's list knows its rows as keywords in their order; this one only sees whether a drag moved the list,
    what is in it is up to the `find` of the caller.

    A drag holds still before the finger lifts (Control.drag), so the list does not fling: it moves as far as the
    finger did. After a drag the list is read once it stands still: once the list does, what plays inside of it goes on.
    """
    # A drag is a random 65 % to 85 % of the height (width) of the list, SRC draggable_list.py:24
    drag_vector = (0.65, 0.85)
    # Runs since the game last missed a drag and took a slow one, every list is dragged slowly until its end. That
    # takes 0.5 s more a drag, a missed one costs 1.8 s: worth it only while the host is busy
    slow = Timer(1800)

    def __init__(self, name, area, direction='down', drag_vector=None, drag_area=None, close=None):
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
            close (Asset): X of the dialog a card opens on a tap. A drag that the game took for a tap is done again
                once the dialog is closed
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
        self.close = close
        # The last drag opened a card
        self.tapped = False
        # Both ends of a drag stay in drag_area: beside a gap of 13 px is a card, a lost drag that ends there taps it
        # (闪亮奇珍 on JP, 2026-12-23: the purchase card of a recipe opened)
        x, y = (int(np.clip((self.drag_area[i + 2] - self.drag_area[i]) // 2 - 3, 0, 10)) for i in (0, 1))
        self.point_random = (-x, -y, x, y)
        # Where the view is, in px from where the caller set it to 0 (the start of the list, when its page opens): every
        # drag is measured from then on. None if it is not known, a list whose place nobody asks for is not measured
        self.offset = None
        # Moves since the script started after which the views shared nothing
        self.unseen = 0

    @property
    def vertical(self):
        return self.direction in ('up', 'down')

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
        if self.offset is not None:
            # A long drag and what the list creeps on after it would leave too little of the view to measure by
            vector = min(vector, 1 - 2 * VIEW_SHIFT_OVERLAP / (height if self.vertical else width))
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

        A drag that did nothing is repeated slowly before it counts as the end: a game that draws few frames
        misses normal ones (the bag 12-05, 建筑管理 12-17: a scan stopped in the middle and the rest was "not there").
        So callers need no repeat of their own.

        Args:
            main (ModuleBase):
            forward (bool): True to show what comes after the view, False what comes before it

        Returns:
            bool: If the list moved, False at its end
        """
        return self._drag_or_slow(main, lambda: self.drag_points(forward)) is not None

    @staticmethod
    def is_slow():
        """
        Returns:
            bool: If the game missed a drag in the last 30 min
        """
        if not DragList.slow.started():
            return False
        if DragList.slow.reached():
            logger.info('No drag missed for 30 min, normal drags again')
            DragList.slow.clear()
            return False
        return True

    def learn_slow(self):
        """
        The game missed a drag of this list
        """
        if not self.is_slow():
            logger.info(f'{self} missed a drag, slow drags in all lists for 30 min')
        DragList.slow.reset()

    def close_card(self, main):
        """
        Closes a card that a drag opened, with its X.

        Args:
            main (ModuleBase):

        Returns:
            bool: If one was open. The list is on screen again

        Raises:
            GameStuckError: If it does not close
        """
        if self.close is None or not main.appear(self.close):
            return False
        logger.warning(f'{self}: a drag was taken for a tap and opened a card, close it')
        for _ in main.loop(timeout=20):
            if not main.appear(self.close):
                break
            main.click_interval(self.close, interval=2)
        else:
            raise GameStuckError(f'The card opened from {self} does not close')
        self.wait_until_still(main)
        return True

    def _drag_or_slow(self, main, points):
        """
        Args:
            main (ModuleBase):
            points (callable): () -> start and end of a drag. The slow one starts somewhere else, what is under the
                finger may have taken the first one

        Returns:
            int | None: As _drag()
        """
        moved = self._drag_no_tap(main, points, slow=self.is_slow())
        if moved is not None:
            return moved
        # One end of the list is one click in the record
        main.device.click_record_pop(f'{self.name}_DRAG')
        unseen = self.unseen
        moved = self._drag_no_tap(main, points, slow=True)
        # A picture that only changed is no move, it tells nothing of the device
        if moved is not None and self.unseen == unseen:
            self.learn_slow()
        return moved

    def _drag_no_tap(self, main, points, slow=False):
        """
        One that opened a card says nothing of the list, another one from somewhere else does.

        Returns:
            int | None: As _drag()
        """
        for _ in range(DRAG_TAPS):
            self.tapped = False
            moved = self._drag(main, *points(), slow=slow)
            if not self.tapped:
                break
            slow = True
        return moved

    def _drag(self, main, p1, p2, slow=False):
        """
        Returns:
            int | None: px the list went on, negative if back; 0 if it moved and its place is not known, None if it did
                not move
        """
        name = f'{self.name}_DRAG'
        if self.close is not None:
            # A card the last drag opened may come late: no finger on a dialog that sells something
            main.device.screenshot()
            self.close_card(main)
        before = main.image_crop(self.area)
        main.device.drag(p1, p2, point_random=self.point_random, name=name, slow=slow)
        # Nothing moved yet: the picture may lag behind the finger, up to 2 s on a busy host and more than two looks (JP
        # and CN cloud, 2026-12-23). A drag on top of one that is only late would skip a view
        self.wait_until_still(main, before, late=Timer(0.8, count=3))
        self.tapped = self.close_card(main)
        if self.tapped:
            self.learn_slow()
            return None
        after = main.image_crop(self.area)
        # Moved by whole rows of one height a list looks much like it did: 0.61 in 神奇动物商店, 0.69 in 祖灵战歌, and
        # 0.75 is what buildings at work leave of a list at rest. So it did not move only if no distance the finger can
        # have moved it fits better. A third more than the finger, it may glide
        finger = p1[1] - p2[1] if self.vertical else p1[0] - p2[0]
        reach = int(abs(finger) * 1.3) + VIEW_STILL_PX
        distances = range(-VIEW_STILL_PX, reach) if finger > 0 else range(VIEW_STILL_PX, -reach, -1)
        shift = view_shift(before, after, distances, vertical=self.vertical, finger=finger)
        if shift is not None and VIEW_STILL_PX < abs(shift) < abs(finger) * 0.6:
            # So little is the end of the list, maybe pulled past it: on a busy host it hangs there for two looks before
            # it springs back (JP, 2026-12-23: 111 px). The shorter the finger's way, the greater the share of the pull
            self.wait_until_still(main, after, late=Timer(0.4, count=2))
            after = main.image_crop(self.area)
            shift = view_shift(before, after, distances, vertical=self.vertical, finger=finger)
        if shift is not None and abs(shift) <= VIEW_STILL_PX:
            logger.attr(self.name, 'not moved')
            return None
        main.device.click_record_remove(name)
        if shift is None:
            # No proof the other way round: cards of one height look alike, 闪亮奇珍 a row further still has a distance
            self.unseen += 1
            logger.warning(f'{self} moved, but the views share nothing: what is between them was not seen')
        if self.offset is None:
            logger.attr(self.name, 'moved')
            return 0
        if shift is None:
            logger.attr(self.name, 'moved, no telling how far')
            self.offset = None
            return 0
        if self.direction in ('up', 'left'):
            # on is where the picture goes down (to the right)
            shift = -shift
        self.offset += shift
        logger.attr(self.name, f'moved {shift} to {self.offset}')
        return shift

    def move(self, main, distance, near=MOVE_MIN):
        """
        Move the list by a distance, to go to a place that is known instead of looking for it view by view. `offset`
        has to be known.

        Args:
            main (ModuleBase):
            distance (int): px to go on, negative to go back. Not past the start of the list
            near (int): px from there that will do, no drag is spent on them. A finger does not go under MOVE_MIN

        Returns:
            bool: If `offset` tells where the list is now: there, or at its end before that. False if a view could not
                be told from the one before
        """
        length = self.area[3] - self.area[1] if self.vertical else self.area[2] - self.area[0]
        # Enough of the view stays in view to measure by
        reach = min(int(length * self.drag_vector[1]), length - 2 * VIEW_SHIFT_OVERLAP)
        target = max(self.offset + distance, 0)
        while self.offset is not None and abs(target - self.offset) >= max(near, MOVE_MIN):
            step = int(np.clip(target - self.offset, -reach, reach))
            # The finger goes the other way than the view
            finger = -step if self.direction in ('down', 'right') else step
            vector = (0, finger) if self.vertical else (finger, 0)
            if self._drag_or_slow(main, lambda: random_rectangle_vector(vector, self.drag_area)) is None:
                # Its end
                break
        return self.offset is not None

    def is_same_view(self, before, after):
        """
        Args:
            before (np.ndarray): Crop of the list
            after (np.ndarray):

        Returns:
            bool: If the list stands at the same place in both, or as good as. Two looks of one wait, `_drag` tells
                a list that moved by whole rows
        """
        # 0 first: on a view of straight lines every distance is as good
        distances = sorted(range(-VIEW_STILL_PX, VIEW_STILL_PX + 1), key=abs)
        return view_shift(before, after, distances, vertical=self.vertical) is not None

    def wait_until_still(self, main, before=None, late=None):
        """
        Take screenshots until the list stands still after a drag. A look takes 0.3 s on the cloud and up to 1 s on a
        busy host, so none is spent that tells nothing.

        A list dragged past its end springs back (the order board, live 2026-12-23: 85 px on in the first look, back in
        the second), so it is still once two looks in a row show the same place, whatever the first one shows.

        Args:
            main (ModuleBase):
            before (np.ndarray): Crop of the list before the drag, default the current screenshot
            late (Timer): How long to wait for the first move
        """
        if before is None:
            before = main.image_crop(self.area)
        still = (late or Timer(0.2, count=1)).start()
        for _ in main.loop(skip_first=False, timeout=Timer(3, count=10)):
            image = main.image_crop(self.area)
            if not self.is_same_view(before, image):
                before = image
                still = Timer(0.2).start()
            elif still.reached():
                break
        else:
            # No list of the script moves that long by itself: a defect to look into, not a wait to live with
            logger.warning(f'{self} did not come to rest')

    def insight(self, main, find, forward=True, skip_first_screenshot=True):
        """
        Drag the list on until `find()` returns something (SRC draggable_list.py:157 insight_row): look, drag,
        wait until it stands still, look again; the list ended once drag() does not move it.

        Args:
            main (ModuleBase):
            find (callable): Reads the current screenshot, returns what it looks for, or None
            forward (bool): True to go on towards the end of the list, False back towards its start
            skip_first_screenshot (bool):

        Returns:
            What find() returned, None if the list ended without it. The list stays where it was found.
        """
        logger.info(f'Insight {self}, forward={forward}')
        for _ in main.loop(skip_first=skip_first_screenshot):
            found = find()
            if found is not None:
                return found
            if not self.drag(main, forward=forward):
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
        self.offset = 0
