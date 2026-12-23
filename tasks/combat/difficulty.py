import math

import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.combat.prepare.asset import DIFFICULTY_LOCK
from module.base.button import ClickButton
from tasks.base.ui import UI

DIFFICULTY_NAMES = ['I', 'II', 'III', 'IV', 'V', 'VI']
# Seconds and looks a bar must read the same: it slides in with its page, and while it does the locks are missing and
# the ring sits on I (往厄残影 12-07 .. 12-21: 4 of 10 pages read VI and I, 0.2 s after the page was there)
BAR_STABLE = 0.6
BAR_STABLE_COUNT = 3


class DifficultyBar:
    """
    The row of difficulties of a catalog: I, II, ... then locks.
    The selected one sits in a white ring and has a colored numeral.
    """

    def __init__(self, name, first, pitch=55.6, count=6, radius=17):
        """
        Args:
            name (str):
            first (tuple[int, int]): Center of difficulty I
            pitch (float): Distance between two difficulties
            count (int):
            radius (int): Radius of the white ring around the selected one
        """
        self.name = name
        self.first = first
        self.pitch = pitch
        self.count = count
        self.radius = radius

    def center(self, index):
        x, y = self.first
        return int(round(x + self.pitch * index)), y

    @property
    def area(self):
        x1, y = self.center(0)
        x2, _ = self.center(self.count - 1)
        return x1 - 25, y - 22, x2 + 25, y + 22

    def button(self, index):
        x, y = self.center(index)
        return ClickButton((x - 15, y - 15, x + 15, y + 15), name=f'{self.name}_{DIFFICULTY_NAMES[index]}')

    def ring_score(self, image, index):
        """
        Returns:
            float: Ratio of white pixels on the ring around a difficulty
        """
        cx, cy = self.center(index)
        white = image.min(axis=2) >= 180 if image.ndim == 3 else image >= 180
        best = 0.
        # The ring is 1-2 px wide, try the radius and the center within 1 px
        for r in (self.radius - 1, self.radius, self.radius + 1):
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    hit = 0
                    for k in range(36):
                        theta = 2 * math.pi * k / 36
                        x = int(round(cx + dx + r * math.cos(theta)))
                        y = int(round(cy + dy + r * math.sin(theta)))
                        hit += bool(white[y, x])
                    best = max(best, hit / 36)
        return best


class CombatDifficulty(UI):
    def difficulty_selected(self, bar):
        """
        Args:
            bar (DifficultyBar):

        Returns:
            int | None: Index of the selected difficulty, 0 is I
        """
        image = self.device.image
        scores = [bar.ring_score(image, i) for i in range(bar.count)]
        index = int(np.argmax(scores))
        if scores[index] < 0.5:
            return None
        return index

    def difficulty_unlocked(self, bar):
        """
        Returns:
            int: Number of unlocked difficulties
        """
        locks = self.match_multi(DIFFICULTY_LOCK, search=bar.area)
        xs = set()
        for lock in locks:
            xs.add(round(((lock.area[0] + lock.area[2]) / 2 - bar.first[0]) / bar.pitch))
        locked = len([x for x in xs if 0 <= x < bar.count])
        return bar.count - locked

    # If the bar of the last difficulty_wait() stood still: only then its locks are known
    difficulty_stood = False

    def difficulty_wait(self, get_bar, timeout=6):
        """
        Wait until the bar reads the same for a moment: its place, its locks and the selected difficulty.

        Args:
            get_bar (Callable): Returns the DifficultyBar on the current screenshot
            timeout (int | float):

        Returns:
            tuple[DifficultyBar, int]: The bar and the number of its unlocked difficulties. A bar that never stood
                still counts as unlocked up to the selected difficulty only: a locked one is never clicked

        Pages:
            in: a catalog with this difficulty bar
        """
        stable = Timer(BAR_STABLE, count=BAR_STABLE_COUNT)
        self.difficulty_stood = False
        last = None
        bar = get_bar()
        unlocked = 1
        for _ in self.loop(skip_first=False, timeout=timeout):
            bar = get_bar()
            unlocked = self.difficulty_unlocked(bar)
            selected = self.difficulty_selected(bar)
            state = (bar.first, unlocked, selected)
            if selected is None or selected >= unlocked or state != last:
                last = state
                stable.reset()
                continue
            if stable.reached():
                self.difficulty_stood = True
                return bar, unlocked
        selected = self.difficulty_selected(bar)
        logger.warning(f'{bar.name} does not stand still: {unlocked} unlocked, selected {selected}')
        return bar, 1 if selected is None else min(selected + 1, unlocked)

    def difficulty_set(self, bar, difficulty, lower=0, skip_first_screenshot=True):
        """
        Args:
            bar (DifficultyBar):
            difficulty (str): 'highest' or one of I, II, ... VI
            lower (int): Use the difficulty this many below it, not below I
            skip_first_screenshot (bool):

        Returns:
            str: The difficulty selected, may be lower than asked if not unlocked

        Pages:
            in: a catalog with this difficulty bar
        """
        _, unlocked = self.difficulty_wait(lambda: bar)
        logger.attr(f'{bar.name}Unlocked', DIFFICULTY_NAMES[max(unlocked - 1, 0)])
        if difficulty == 'highest':
            index = unlocked - 1
        else:
            index = DIFFICULTY_NAMES.index(difficulty)
            if index >= unlocked:
                logger.warning(f'Difficulty {difficulty} is not unlocked yet, '
                               f'use {DIFFICULTY_NAMES[unlocked - 1]}')
                index = unlocked - 1
        index = max(index - lower, 0)
        name = DIFFICULTY_NAMES[index]
        logger.info(f'{bar.name} set to {name}')

        button = bar.button(index)
        click_timer = Timer(1.5, count=3)
        # The ring moves over, one look may catch it on its way
        confirm = Timer(0.3, count=2).start()
        for _ in self.loop(skip_first=skip_first_screenshot):
            current = self.difficulty_selected(bar)
            logger.attr(bar.name, None if current is None else DIFFICULTY_NAMES[current])
            if current == index:
                if confirm.reached():
                    break
                continue
            confirm.reset()
            if click_timer.reached():
                self.device.click(button)
                click_timer.reset()
                continue
        return name
