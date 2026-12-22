from datetime import timedelta

from alasio.base.scheduler.task_entry import alasio_task
from alasio.base.timer import getnow
from alasio.logger import logger

from module.notify import notify_lang, send
from module.report import report_of


class DailyReport:
    """
    今日收获: what the game day brought and what stayed undone, in the log at the hour of the setting and as a message
    if the player wants one. Its button shows the report of now, without a message.
    """

    def __init__(self, config, device=None):
        self.config = config
        self.device = device

    def next_run(self):
        """
        Returns:
            datetime: The next time the clock of this computer shows the hour of the setting
        """
        now = getnow().astimezone()
        target = now.replace(hour=self.config.DailyReport.Hour, minute=0, second=0, microsecond=0)
        return target if target > now else target + timedelta(days=1)

    @alasio_task('DailyReport')
    def run(self):
        by_hand = getattr(self.config, 'single_task', False)
        due = None if by_hand else self.config.Scheduler.NextRun
        if due is not None and due.year <= 2020:
            # The first time: there is no day to report yet, wait for the hour
            self.config.task_delay(target=self.next_run())
            return
        logger.hr('Daily report', level=1)
        title, lines = report_of(self.config, when=due, lang=notify_lang(self.config))
        logger.info(title)
        for line in lines:
            logger.info(line)
        if by_hand:
            return
        send(self.config, 'report', title, lines)
        self.config.task_delay(target=self.next_run())
