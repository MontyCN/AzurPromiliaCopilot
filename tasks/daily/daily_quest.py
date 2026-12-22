from alasio.base.scheduler.task_entry import alasio_task
from alasio.logger import logger

from tasks.base.page import page_activity
from tasks.daily.activity import ActivityUI
from tasks.daily.calls import ACTIVITY_FULL, quests_delay


class DailyQuest(ActivityUI):
    # Quest lists of the last run, {tab: [QuestRow, ...]}, for tasks that want to know what is left to do
    quests = {}

    def activity_tab_run(self, tab):
        """
        Claim the quests and chests of one tab, read its points.

        Args:
            tab (str): daily, weekly

        Returns:
            int: Activity points

        Pages:
            in: Any
            out: page_activity
        """
        logger.hr(f'Activity {tab}', level=2)
        self.activity_tab_set(tab)
        points = self.activity_points()
        rows = self.activity_rows(tab=tab)
        # Claimable quests are sorted to the top of the list, the list needs no scan
        # when the points are full and the first row has nothing to claim
        if points >= 100 and not any(row.state == 'claimable' for row in rows):
            logger.info(f'Activity {tab} is full')
            quests = rows
        else:
            quests = self.activity_sweep(tab)
            self.device.screenshot()
            points = self.activity_points()

        if self.activity_claim_chests(points):
            points = self.activity_points()

        logger.attr(f'Activity {tab}', f'{points}/100')
        for row in quests:
            logger.info(f'Quest {tab}: {row}')
        DailyQuest.quests[tab] = quests
        return points

    @alasio_task('DailyQuest')
    def run(self):
        self.ui_ensure(page_activity)
        daily = self.activity_tab_run('daily')
        self.config.DailyActivity.set(daily)
        weekly = self.activity_tab_run('weekly')
        self.config.WeeklyActivity.set(weekly)
        quests_delay(self.config, retry=daily < ACTIVITY_FULL)
