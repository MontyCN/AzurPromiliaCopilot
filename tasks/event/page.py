"""
The way to an event of type 100 (祖灵战歌): its tab of the events page and its stage page, for the stages
(tasks/event/stage.py) and the shop (tasks/event/shop.py) of the event.
"""
import re
from datetime import timedelta

from alasio.base.timer import Timer, getnow
from alasio.logger import logger

from assets.base.page.asset import MENU_CLOSE
from assets.event.stage.asset import EVENT_GOTO_STAGE, EVENT_STAGE_CHECK
from assets.freebies.asset import EVENT_CHECK
from module.base.button import ClickButton
from module.base.server_day import server_now
from module.ocr.ocr import Ocr
from module.ui.draggable_list import DragList
from tasks.base.page import page_event
from tasks.base.ui import UI
from tasks.event.keywords import GameEvent
from tasks.event.record import event_record_set

EVENT_TYPE_STAGE = 100

# Tabs of the events page. The label of the selected one is a banner that begins further right, at 131 to 138 instead
# of 60 to 80. Its center tells nothing, names differ in length
OCR_EVENT_TABS = Ocr((60, 100, 300, 640), name='OCR_EVENT_TABS')
EVENT_TABS = DragList('EVENT_TABS', area=(20, 100, 300, 600), drag_vector=(0.55, 0.65), drag_area=(140, 200, 160, 540))
EVENT_TAB_SELECTED_X = 105
# 剩余：13日18时
OCR_EVENT_LEFT = Ocr((398, 34, 525, 60), name='OCR_EVENT_LEFT')


def time_left(text):
    """
    Args:
        text (str): Countdown of an event, 剩余：13日18时, 残り：5時間20分

    Returns:
        timedelta | None:
    """
    found = [re.search(rf'(\d+)\s*{unit}', text) for unit in ('[日天]', '小?[时時]', '分')]
    if not any(found):
        return None
    days, hours, minutes = [int(m[1]) if m else 0 for m in found]
    return timedelta(days=days, hours=hours, minutes=minutes)


def event_end(left, now=None):
    """
    Events end a minute before a full hour, and their countdown drops what is less than its last unit.

    Args:
        left (timedelta): From time_left()
        now (datetime): Default now

    Returns:
        datetime: On the clock of the server
    """
    end = server_now(now or getnow()) + left + timedelta(hours=1)
    return end.replace(minute=0, second=0, microsecond=0) - timedelta(minutes=1)


class EventPage(UI):
    def is_event_stage_page(self):
        return self.appear(EVENT_STAGE_CHECK) and self.appear(MENU_CLOSE)

    @staticmethod
    def event_stage_events():
        """
        Returns:
            list[GameEvent]: Events with stages, of the game data
        """
        return [event for event in GameEvent.all() if event.type == EVENT_TYPE_STAGE]

    def event_tab_find(self, event):
        """
        Returns:
            tuple[ClickButton, bool] | None: The tab of an event on screen, and if it is the selected one
        """
        for result in OCR_EVENT_TABS.detect_and_ocr(self.device.image):
            if GameEvent.find_ocr(result.ocr_text) == event:
                x, y = result.center
                button = ClickButton((x - 45, y - 12, x + 45, y + 12), name='EVENT_TAB')
                return button, result.box[0] > EVENT_TAB_SELECTED_X
        return None

    def event_tab_show(self, event):
        """
        Brings the tab of an event into view. To be done again when it can not be read any more: a tab that is selected
        becomes a higher banner, and the last one in view goes half below the end of the list.

        Returns:
            bool: False if the events page has no tab of the event

        Pages:
            in, out: page_event
        """
        if EVENT_TABS.insight(self, find=lambda: self.event_tab_find(event)) is None \
                and EVENT_TABS.insight(self, find=lambda: self.event_tab_find(event), forward=False) is None:
            logger.info(f'The events page has no {event.cn}')
            return False
        return True

    def event_tab_enter(self, event):
        """
        A list that takes no drag looks like one that has ended: before a tab counts as missing, the page is opened
        once more. On 12-23 four drags in a row did nothing, the next time the tab was there.

        Returns:
            bool: False if the events page has no tab of the event

        Pages:
            in: Any
            out: page_event, the tab on screen if it has one
        """
        for again in (False, True):
            if again:
                logger.info('Open the events page once more')
                self.ui_goto_main()
            self.ui_ensure(page_event)
            # The tabs slide in after the page opens
            self.wait_until_stable(EVENT_TABS.button, timeout=Timer(3, count=6))
            if self.event_tab_show(event):
                return True
        return False

    def event_tab_gone(self, event):
        """
        Looks for a tab that can not be read any more. The next page may open meanwhile, then nothing is known of it.

        Returns:
            bool: If the events page is there and has no tab of the event

        Pages:
            in: page_event
            out: page_event, or the page that was opening
        """
        if self.event_tab_show(event):
            return False
        self.device.screenshot()
        return self.appear(EVENT_CHECK)

    def event_stage_enter(self, event):
        """
        Returns:
            bool: False if the events page has no tab of the event

        Pages:
            in: Any
            out: page_event_stage, or page_event without the tab
        """
        logger.hr('Event stage enter', level=2)
        self.device.screenshot()
        if self.is_event_stage_page():
            return self.event_stage_wait(event)
        if not self.event_tab_enter(event):
            return False
        return self.event_stage_wait(event)

    def event_stage_wait(self, event):
        """
        From the tab of the event to its stages. The first visit has a guide of speech bubbles on the page.

        Returns:
            bool: False if the stages did not open

        Pages:
            in: page_event with the tab on screen, or page_event_stage
            out: page_event_stage
        """
        settled = Timer(2, count=4).start()
        hidden = Timer(2, count=2)
        # Less than what counts as stuck
        for _ in self.loop(timeout=45):
            if self.handle_guide_bubble():
                settled.reset()
                continue
            if self.is_event_stage_page():
                if settled.reached():
                    return True
                continue
            settled.reset()
            if self.handle_reward():
                continue
            if self.appear(EVENT_CHECK):
                tab = self.event_tab_find(event)
                if tab is None:
                    if hidden.start().reached():
                        hidden.clear()
                        if self.event_tab_gone(event):
                            return False
                    continue
                hidden.clear()
                button, selected = tab
                if not selected:
                    self.click_interval(button, interval=2)
                elif self.appear(EVENT_GOTO_STAGE):
                    self.click_interval(EVENT_GOTO_STAGE, interval=3)
                continue
            hidden.clear()
        logger.warning(f'The stages of {event.cn} did not open')
        return False

    def event_read_left(self, event):
        """
        Keep the end of the event, from its countdown

        Pages:
            in: page_event_stage
        """
        left = time_left(OCR_EVENT_LEFT.ocr_single_line(self.device.image))
        if left is None:
            return
        end = event_end(left)
        logger.attr('EventEnd', end)
        event_record_set(self.config, event.id, end=int(end.timestamp()), seen=int(getnow().timestamp()))
