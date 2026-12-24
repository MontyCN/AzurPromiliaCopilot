import re
from contextlib import contextmanager

import numpy as np
from alasio.base.timer import Timer
from alasio.logger import logger

from assets.base.page.asset import LOADING_HOUSE, LOADING_KIBO, LOADING_SKY, MENU_BACK, MENU_CLOSE
from assets.base.popup.asset import POPUP_CANCEL, POPUP_CLOSE, POPUP_CONFIRM
from assets.kibo.card.asset import CARD_BIG
from assets.kibo.catch.asset import GET_PET_CHECK, STARLINK_CHECK
from module.base.button import get_button
from module.base.frames import save_frame
from module.base.private import mask_private_pages
from module.exception import NeedPlayerError, OtherDeviceError, server_notice
from module.ocr.ocr import Ocr
from tasks.base.guide import GuideHandler

# Seconds without a known page and without a click before the way out is looked for: a page fades in, a teleport loads
RESCUE_WAIT = 6
# Seconds between two steps
RESCUE_INTERVAL = 2
# BACK is the last step: a loading screen nobody knows (is_loading() has three) shows nothing else to press either
RESCUE_BACK_WAIT = 15
RESCUE_BACK_LIMIT = 3
RESCUE_BACK_INTERVAL = 4
# Steps in one go: a page that comes back each time is no way out
RESCUE_STEP_LIMIT = 8
# The text of the dialog 提示, one to three lines between its title and its buttons
DIALOG_AREA = (250, 290, 1030, 440)
OCR_DIALOG = Ocr(DIALOG_AREA, name='OCR_DIALOG')
# The line that says how to close an overlay, wherever the overlay puts it
OCR_RESCUE_BLANK = Ocr((440, 600, 840, 715), name='OCR_RESCUE_BLANK')
# (tap, where or what happens) of 点击空白处关闭 / 点击任意处继续, JP タップして閉じる / 続ける / 空白部分をタップ
BLANK_TAP = ('点击', 'タップ')
BLANK_LEAVE = ('空白', '关闭', '继续', '返回', '閉', '続')


def is_blank_hint(text):
    """
    Args:
        text (str): A line read at the bottom of the screen

    Returns:
        bool: If it says that a tap closes the overlay
    """
    return any(word in text for word in BLANK_TAP) and any(word in text for word in BLANK_LEAVE)  # cn-only: both listed


def is_dialog(image):
    """
    Args:
        image (np.ndarray):

    Returns:
        bool: If the screenshot shows a dialog 提示
    """
    return any(get_button(button).match(image) for button in (POPUP_CLOSE, POPUP_CANCEL, POPUP_CONFIRM))


def read_dialog(image):
    """
    Args:
        image (np.ndarray):

    Returns:
        str: What the dialog 提示 on the screenshot says, its lines joined. It goes to the log, so no UID and no
            nickname
    """
    # Read whether it looks like a dialog or not: the plate of the player may be in the area
    image = image.copy()
    mask_private_pages(image)
    text = ''.join(r.ocr_text for r in OCR_DIALOG.detect_and_ocr(image)).replace(' ', '')
    return re.sub(r'\d{7,}', '***', text)


def find_client_check(images, last_image=None, limit=5):
    """
    A task may have confirmed the dialog before anyone read it, the last screenshots still have it.

    Args:
        images (list[np.ndarray]): The last screenshots, the newest at the end
        last_image (np.ndarray): Read whether it looks like a dialog or not: nobody has seen the one of this report,
            it may have other buttons
        limit (int): Dialogs to read at most, each takes a moment

    Returns:
        tuple[NeedPlayerError | OtherDeviceError, np.ndarray]: The report of the game, or that the account logged in
            on another device, and its screenshot; None if there is none
    """
    if last_image is not None:
        error = server_notice(read_dialog(last_image))
        if isinstance(error, (NeedPlayerError, OtherDeviceError)):
            return error, last_image
    last = None
    x1, y1, x2, y2 = DIALOG_AREA
    for image in reversed(images):
        if limit <= 0:
            break
        if not is_dialog(image):
            continue
        area = image[y1:y2, x1:x2].astype(np.int16)
        # The same dialog on many screenshots is read once
        if last is not None and np.array_equal(area.shape, last.shape) and np.abs(area - last).max() < 40:
            continue
        last = area
        limit -= 1
        error = server_notice(read_dialog(image))
        if isinstance(error, (NeedPlayerError, OtherDeviceError)):
            return error, image
    return None


class RescueHandler(GuideHandler):
    """
    The way out of a screen no page and no handler knows: what every screen of the game offers to leave it. Nothing is
    ever confirmed and no button with a price or an effect is pressed, only the X, 取消, the return arrow, the line
    点击空白处关闭 and BACK.
    """
    _rescue_off = False

    @contextmanager
    def rescue_off(self):
        """
        No rescue inside, for a screen that must not be left, e.g. while a kibo is caught

        Examples:
            with self.rescue_off():
                self.catch()
        """
        before = self._rescue_off
        self._rescue_off = True
        try:
            yield
        finally:
            self._rescue_off = before

    def rescue_reset(self, wait=RESCUE_WAIT, back_wait=RESCUE_BACK_WAIT):
        """
        The screen is known or something was clicked: the time without either starts anew

        Args:
            wait (int): Seconds before the first step
            back_wait (int): Seconds before BACK
        """
        self._rescue_wait = Timer(wait).start()
        self._rescue_back_wait = Timer(back_wait).start()
        self._rescue_step = Timer(RESCUE_INTERVAL)
        self._rescue_steps = 0
        self._rescue_backs = 0

    def is_known_screen(self):
        """
        Returns:
            bool: If the screen is a page of the page graph, see UI
        """
        return False

    def is_loading(self):
        """
        Returns:
            bool: On a loading screen of a page: it ends by itself, 25-45 s on a slow device
        """
        return self.appear(LOADING_SKY) or self.appear(LOADING_KIBO) or self.appear(LOADING_HOUSE)

    def is_catching(self):
        """
        Returns:
            bool: In the star-link mode or on the showcase of a new kibo, where 一键放生 is one of the buttons: never
                touched here, tasks/kibo/catch.py knows them
        """
        return self.appear(STARLINK_CHECK) or self.appear(CARD_BIG) or self.appear(GET_PET_CHECK)

    def dialog_text(self):
        """
        Returns:
            str: What the dialog 提示 on the screen says, its lines joined
        """
        return read_dialog(self.device.image)

    def _rescue_notice(self):
        """
        A dialog that ends the game is not closed but told to the scheduler, which restarts the game or waits

        Raises:
            GameNotRunningError: If a dialog says that the connection is gone, the account logged in elsewhere, the
                servers are down or an update is due
            NeedPlayerError: If the game reports the client
        """
        if any(self.appear(button) for button in (POPUP_CLOSE, POPUP_CANCEL, POPUP_CONFIRM)):
            text = self.dialog_text()
            logger.attr('Dialog', text)
            error = server_notice(text)
            if error is not None:
                if not isinstance(error, NeedPlayerError):
                    save_frame(self.device.image, 'rescue', 'server_notice', keep=100)
                raise error

    def _rescue_blank(self):
        """
        Returns:
            bool: If the hint of an overlay was tapped
        """
        for result in OCR_RESCUE_BLANK.detect_and_ocr(self.device.image):
            if is_blank_hint(result.ocr_text.replace(' ', '')):
                self.device.click(result.button)
                return True
        return False

    def _rescue_click(self):
        """
        Returns:
            str: The step taken, '' if the screen offers none

        Raises:
            GameNotRunningError: See _rescue_notice()
        """
        self._rescue_notice()
        # A message or a question: its X answers nothing
        if self.appear_then_click(POPUP_CLOSE, interval=0):
            return 'X of the dialog'
        # The label has to be 取消: 继续挑战 of the abyss has 放弃挑战 at this place
        if self.appear_then_click(POPUP_CANCEL, interval=0):
            return 'cancel'
        for button, step in ((MENU_CLOSE, 'X of the page'), (MENU_BACK, 'return arrow')):
            # Over the 3D scene the background behind the white glyph changes
            if self.appear(button) or self.match_white(button):
                self.device.click(button)
                return step
        if self._rescue_blank():
            return 'blank area'
        if self._rescue_back_wait.reached() and self._rescue_backs < RESCUE_BACK_LIMIT:
            self._rescue_backs += 1
            self._rescue_step = Timer(RESCUE_BACK_INTERVAL)
            self.device.key_back()
            return 'BACK'
        return ''

    def ui_rescue(self, known=False):
        """
        Call it in a state loop on a screen nothing else handled; `rescue_reset()` before the loop and whenever the
        screen was known or a click was made.

        Args:
            known (bool): True to leave the pages of the page graph too

        Returns:
            bool: If a step was taken

        Raises:
            GameNotRunningError: If a dialog says that the game can not go on
        """
        if self._rescue_off or not self._rescue_wait.reached() or not self._rescue_step.reached():
            return False
        self._rescue_step.reset()
        if self.is_loading():
            # BACK would leave the page that is on its way. A game that hangs here ends in the stuck check of Device
            self.rescue_reset()
            return False
        if not known and self.is_known_screen():
            self.rescue_reset()
            return False
        if self._rescue_steps >= RESCUE_STEP_LIMIT or self.is_catching():
            return False
        image = self.device.image
        step = self._rescue_click()
        if not step:
            return False
        self._rescue_steps += 1
        logger.warning(f'Rescue: {step}')
        # What was not known is worth knowing
        if self._rescue_steps == 1:
            save_frame(image, 'rescue', step.replace(' ', '_'), keep=100)
        self._rescue_step.reset()
        return True
