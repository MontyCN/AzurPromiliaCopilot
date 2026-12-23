import os
import time
from datetime import datetime, timedelta

import numpy as np
from alasio.backend.worker.bridge import BackendBridge
from alasio.base.scheduler import scheduler as upstream
from alasio.base.scheduler.configwatcher import ConfigWatcher
from alasio.base.scheduler.scheduler import SchedulerError, SchedulerStop
from alasio.base.scheduler.task_record import TaskRecord, TaskRecordError
from alasio.base.state import TaskState
from alasio.base.timer import getnow
from alasio.ext import env
from alasio.ext.cache import cached_property
from alasio.logger import logger

from module import notify
from module.base.server_day import server_day
from module.base.frames import save_frame
from module.base.private import learn_from_plate, mask_result_plates, result_plate
from module.config._index.task_entry import TaskEntryGenerated
from module.config.config_file import ConfigFile
from module.config.texts import task_name
from module.error_zip import ErrorZip, error_header
from module.exception import (
    BrowserInUseError, EmulatorNotRunningError, FieldCombatBlockedError, GameBugError, GameNotRunningError,
    GamePageUnknownError, GameStuckError, GameTooManyClickError, GuideWaitsError, NeedPlayerError,
    OtherDeviceError, RequestHumanTakeover, ScriptError, TaskStop)
from module.explain import LANGS, explain
from module.history import DayHistory
from module.pause import (
    OUTAGE_GAP_MINUTES, RESET, RESTART_TASKS, SPENDING_TASKS, STOP_FAILURES, WAIT_MINUTES, WEEKLY_RESET, FailureStreak,
    PauseRecord, apc_version)
from module.turns import OPEN_ENDED, SHORT_SLICE_DELAY, SHORT_SLICE_SECONDS, Turn, TurnRecord, turn_keep_due

# Areas blacked out on the screenshots of error logs, (x1, y1, x2, y2) at 1280x720.
# Users attach log/error/<time>_<config>.zip to bug reports, the screenshots must not tell who the player is.
PRIVACY_AREAS = (
    # UID:xxxxxxxxxxx at the bottom left of every page, at the same place whatever the latency on its left
    (98, 690, 244, 720),
    # Nickname of the player in the main menu
    (116, 40, 396, 86),
    # Nickname in the damage row of the combat HUD, "1P <nickname> <damage>"
    (16, 276, 256, 310),
    # Names under the three team cards of 单人挑战, the setup page of commissions:
    # the protagonist carries the nickname, in whichever slot it is
    (650, 552, 1175, 590),
    # Kibo duel: the name plate of the prep page, the name pill of the loading and first-kibo screens,
    # the name over the HP bar of the duel
    (30, 655, 270, 697),
    (0, 108, 160, 142),
    (170, 8, 330, 36),
)

# Restarts of the game before one wait because the WhenTaskQueueEmpty task failed
IDLE_RETRY = 2


def privacy_mask(image, plates=False):
    """
    Args:
        image (np.ndarray): Screenshot
        plates (bool): True if this is one of the pages after 危机讨伐, whether it is recognised or not

    Returns:
        np.ndarray: A copy with the UID and the nickname blacked out
    """
    image = image.copy()
    if plates or result_plate(image) is not None:
        mask_result_plates(image)
    for x1, y1, x2, y2 in PRIVACY_AREAS:
        image[y1:y2, x1:x2] = 0
    return image


# Minutes to the next look at a guide the player is working through
GUIDE_LOOK_MINUTES = 2
# Stops only the player ends, keys of module.explain.EXPLAIN, see Scheduler._mark_stop()
STOP_MARKS = ('client_check', 'account_banned', 'other_device_stop')


class _RestartCalled(Exception):
    """A task run before the wait for the next task called a restart, args[0] is its name"""


class Scheduler(TaskEntryGenerated):
    """
    The scheduler of a config: it picks the next task from the config, waits
    for its time and runs the task entry generated from @alasio_task().
    """

    def create_config(self):
        from module.config.config import Config
        return Config(self.config_name)

    def create_device(self):
        from module.device.config import DeviceConfig
        from module.device.device import create_device
        return create_device(DeviceConfig.from_config(self.config))

    # Tools that never touch the game device and must work even before an emulator
    # or CloudWeb session is connected.
    NO_DEVICE_TASKS = frozenset({'CloudLogin', 'PresetApply', 'Notify', 'DailyReport', 'FeedbackPack'})

    def CloudLogin(self):
        """Run CloudLogin without instantiating the ADB/Cloud game device first."""
        from tasks.tool.cloud_login import CloudLogin
        CloudLogin(config=self.config).run()

    def PresetApply(self):
        """Run PresetApply without instantiating the ADB/Cloud game device."""
        from tasks.tool.preset import PresetApply
        PresetApply(config=self.config).run()

    def Notify(self):
        from tasks.tool.notify import Notify
        Notify(config=self.config).run()

    def DailyReport(self):
        from tasks.tool.daily_report import DailyReport
        DailyReport(config=self.config).run()

    def FeedbackPack(self):
        from tasks.tool.feedback import FeedbackPack
        FeedbackPack(config=self.config).run()

    def ExploreReset(self):
        """Run ExploreReset offline when Action == 'reset_offline', or with device for live panel audit."""
        from tasks.explore.reset import ExploreReset
        action = self.config.cross_get('ExploreReset', 'ExploreReset', 'Action', default='calibrate_and_reset')
        device = None if action == 'reset_offline' else self.device
        ExploreReset(config=self.config, device=device).run()

    def run(self):
        """The loop of the scheduler, the log folder is tidied up before it"""
        from module.base.frames import tidy
        tidy()
        super().run()

    def _is_no_device_run(self, task=None):
        target = task if task is not None else (self.config.task if getattr(self.config, 'single_task', False) else '')
        if target in self.NO_DEVICE_TASKS:
            return True
        if target == 'ExploreReset':
            return self.config.cross_get('ExploreReset', 'ExploreReset', 'Action', default='') == 'reset_offline'
        return False

    def _on_task_switch(self, task):
        if self._is_no_device_run(task) and 'device' not in self.__dict__:
            TaskState.reset_all_subclasses()
            self._send_scheduler_running(task)
            return
        super()._on_task_switch(task)

    def _on_idle(self):
        if self._is_no_device_run(None) and 'device' not in self.__dict__:
            TaskState.reset_all_subclasses()
            self._send_scheduler_running(None)
            return
        super()._on_idle()

    def _skip_first_tasks(self, pending_tasks, next_task):
        """
        Restart tasks that are already due when the scheduler starts are not run, the game is
        taken as the user left it. Differences from upstream:

        - They are delayed to the daily reset of the game at 04:00, not to the 00:00 of the
          static scheduler: the restart at the reset is what picks up the rewards of the new day.
        - A restart that is not due yet when the scheduler starts is a planned one and runs at
          its time. Upstream skips it too, and spins until then if it is the next task.
        - The skip only applies to the first task. When the first task is not a restart, a restart
          called later (game stuck, game not running) runs; upstream would skip that one too, because
          its set of tasks to skip is only cleared after a task has run.
        - When the game is not running there is nothing to take as the user left it: the restart runs.
        """
        if next_task.TaskName not in self.skip_first_tasks:
            self.skip_first_tasks.clear()
            return False

        restart_tasks = []
        for task in pending_tasks:
            if task.TaskName in self.skip_first_tasks:
                restart_tasks.append(task.TaskName)
            else:
                break
        if not restart_tasks:
            self.skip_first_tasks.clear()
            return False
        if not self._game_running():
            logger.info(f'Game is not running, run {restart_tasks} instead of skipping them')
            self.skip_first_tasks.clear()
            return False

        logger.info(f'Skip first tasks: {restart_tasks}')
        with self.config.batch_set():
            for name in restart_tasks:
                self.config.task_delay(server_update='04:00', task=name)
        for name in restart_tasks:
            self.skip_first_tasks.discard(name)
        return True

    def _game_running(self):
        """
        Returns:
            bool: If the game process is running, True when it cannot be told
        """
        try:
            return self.device.app_is_running()
        except Exception as e:
            logger.warning(f'Cannot tell if the game is running: {e}')
            return True

    def _restart_due(self):
        """
        Returns:
            str: Name of a restart task that is due now, '' if none
        """
        now = getnow()
        for name in ('RestartDevice', 'RestartGame'):
            next_run = self.config.cross_get(name, 'Scheduler', 'NextRun')
            if next_run is not None and next_run <= now:
                return name
        return ''

    def _wait_future(self, task, future):
        """
        Before waiting for the next task, upstream runs the WhenTaskQueueEmpty task (GotoMain). When
        that finds the game stuck or not running it calls a restart, but upstream starts watching the
        config only after it, so the restart waited for the next task, hours later. Stop the wait
        instead: the scheduler then picks the restart.
        """
        self._waiting = True
        try:
            return super()._wait_future(task, future)
        except _RestartCalled as e:
            logger.info(f'{e.args[0]} was called before the wait for `{task}`, run it first')
            return False
        finally:
            self._waiting = False

    def _run_task(self, task):
        """
        Differences from upstream: a task that fails is paused while the others go on, see module/pause.py; upstream
        stops the scheduler at the third failure in a row, and at the first exception that is no game error.
        """
        waiting = getattr(self, '_waiting', False)
        counted = not waiting and not getattr(self.config, 'single_task', False)
        if counted:
            self._pause_ended_by_player(task)
        self._task_error = None
        start = time.perf_counter()
        turn = self.config.turn = Turn(task) if task in OPEN_ENDED else None
        try:
            success = self._run_task_once(task)
        finally:
            self.config.turn = None
        if turn is not None and turn.stopped and success:
            turn_keep_due(self.config, task)
        if counted and task in OPEN_ENDED:
            self._turn_result(task, success, seconds=time.perf_counter() - start)
        if waiting and isinstance(self._task_error, OtherDeviceError):
            self._other_device(task, self._task_error, seconds=time.perf_counter() - start)
            raise _RestartCalled('RestartGame')
        if waiting:
            self._idle_failures = 0 if success else getattr(self, '_idle_failures', 0) + 1
            if self._idle_failures > IDLE_RETRY:
                logger.warning(f'{task} failed {self._idle_failures} times in a row, wait where the game is')
            elif not success:
                restart = self._restart_due()
                if restart:
                    raise _RestartCalled(restart)
        elif counted:
            seconds = time.perf_counter() - start
            self._history_done(task, success, self._task_error, seconds)
            self._task_result(task, success, seconds=seconds)
        return success

    def _turn_result(self, task, success, seconds):
        """
        The time an open-ended task had, for the turns between them
        """
        TurnRecord(self.config).add(task, seconds)
        if success and seconds < SHORT_SLICE_SECONDS and not BackendBridge().scheduler_stopping.is_set():
            next_run = self.config.cross_get(task, 'Scheduler', 'NextRun')
            if next_run is not None and next_run <= getnow():
                logger.info(f'{task} wants to go on after {seconds:.0f} s, give others a chance first')
                self.config.task_delay(minute=SHORT_SLICE_DELAY, task=task)

    def _run_task_once(self, task):
        """
        Upstream AlasioScheduler._run_task() that keeps the exception in `self._task_error`, and returns False instead
        of raising SchedulerError where the task alone is to blame.

        Args:
            task (str):

        Returns:
            bool: If run success
        """
        try:
            func = self.__getattribute__(task)
        except AttributeError:
            logger.critical(f'Task function not defined: "{task}"')
            raise SchedulerError from None
        self._task_stopped = False
        try:
            func()
            self._stop_on_client_check(failed=False)
            return True
        except TaskStop:
            self._task_stopped = True
            return True
        except GameNotRunningError as e:
            self._task_error = e
            logger.warning(e)
            self._stop_on_client_check()
            self.config.task_call('RestartGame')
            return False
        except EmulatorNotRunningError as e:
            self._task_error = e
            logger.warning(e)
            self._stop_on_client_check()
            self.config.task_call('RestartDevice')
            return False
        except (GameStuckError, GameTooManyClickError, GameBugError) as e:
            self._task_error = e
            logger.error(e)
            self._stop_on_client_check()
            black = task in SPENDING_TASKS and isinstance(self._task_error, GameStuckError) and self._picture_black()
            self._save_error_log()
            if black:
                # The connection is gone though the client still runs: a cut, not a failure of the task. Nothing to
                # rescue on a black picture
                self._task_error = GameNotRunningError(f'The picture is black: {e}')
                logger.warning(self._task_error)
                self.config.task_call('RestartGame')
                return False
            self._guide_waits()
            # Under a guide that waits for the player no X answers either, a restart leaves the page it is about
            if not isinstance(
                    self._task_error, (GameBugError, FieldCombatBlockedError, GuideWaitsError, OtherDeviceError)) \
                    and self._rescue_game():
                return False
            if isinstance(self._task_error, OtherDeviceError):
                self.config.task_call('RestartGame')
                return False
            logger.warning('Game stuck, game will be restarted in 10 seconds')
            self.config.task_call('RestartGame')
            upstream.interruptable_sleep(10)
            return False
        except RequestHumanTakeover as e:
            logger.critical(e)
            self._save_client_check(e)
            raise SchedulerError from e
        except (SchedulerStop, SchedulerError):
            raise
        except Exception as e:
            self._task_error = e
            self._stop_on_client_check()
            if isinstance(e, GamePageUnknownError):
                logger.error(e)
            else:
                logger.exception(e)
            if isinstance(e, ScriptError):
                logger.critical('This is likely to be a mistake of developers, but sometimes just random issues')
            else:
                self._save_error_log()
            if not self._pause_failed_tasks() and not isinstance(self._task_error, OtherDeviceError):
                raise SchedulerError from e
            # The game may be anywhere: the next task starts from a fresh one
            self.config.task_call('RestartGame')
            return False

    def _picture_black(self):
        """
        Returns:
            bool: If the last screenshots are black. Any page of the game has bright texts and icons
        """
        images = [data['image'] for data in self.device.screenshot_deque][-3:] if 'device' in self.__dict__ else []
        return bool(images) and all(np.percentile(image, 99.5) < 16 for image in images)

    def _stop_on_client_check(self, failed=True):
        """
        After a task, and before the game is restarted after an error: if the game reported the client
        (客户端行为检测异常) in a dialog that was clicked away or on the last screenshot, there is no restart and no
        retry, the player has to look. If it said that the account logged in on another device, that is the error of
        the task.

        Args:
            failed (bool): If the task ended with an error, the last screenshot is read in any case

        Raises:
            SchedulerError: If it did
            OtherDeviceError: If the account logged in elsewhere and the task has no error
        """
        if 'device' not in self.__dict__:
            return
        from tasks.base.rescue import find_client_check
        try:
            dialogs = self.device.dialog_deque
            images = [*dialogs, *(data['image'] for data in self.device.screenshot_deque)]
            dialogs.clear()
            found = find_client_check(images, last_image=images[-1] if failed and images else None)
        except Exception as e:
            logger.warning(f'Last screenshots not checked: {type(e).__name__}: {e}')
            return
        if found is not None:
            error, image = found
            if isinstance(error, OtherDeviceError):
                logger.warning(f'The game said: {error}')
                self._task_error = error
                if not failed:
                    raise error
                return
            logger.critical(error)
            self._save_client_check(error, image)
            raise SchedulerError from error

    def _save_client_check(self, error, image=None):
        """
        Keep the masked screenshot of what the game reported, and the marker of the stop

        Args:
            error (RequestHumanTakeover):
            image (np.ndarray): Default the last one of the device
        """
        self._mark_stop(error)
        # The dialog of a ban shows the UID, there is no picture of it
        if getattr(error, 'key', '') != 'client_check':
            return
        if image is None and 'device' in self.__dict__:
            image = getattr(self.device, 'image', None)
        if image is not None:
            save_frame(privacy_mask(image), 'client_check', 'reported', keep=30)

    def _mark_stop(self, error):
        """
        Some stops only the player ends. The marker config/<config name>.stopped.json keeps `gui.py --run` of a
        restarted computer or container from starting this config again, see module/gui/autorun.py

        Args:
            error (RequestHumanTakeover):
        """
        if getattr(error, 'key', '') not in STOP_MARKS:
            return
        try:
            reason = explain(error)
            data = {lang: f'{reason.title(lang)} | {reason.step(lang)}' for lang in LANGS}
            ConfigFile(self.config_name, 'stopped').save({'key': error.key, 'time': getnow().isoformat(), **data})
        except Exception as e:
            logger.exception(e)

    def _started_by_player(self):
        """
        A start ends what only the player ends: the marker of a stop, and the wait for the player on another device
        """
        if getattr(self, '_start_checked', False):
            return
        self._start_checked = True
        file = ConfigFile(self.config_name, 'stopped')
        key = ''
        if file.exists():
            key = file.load().get('key', '')
            logger.info(f'APC had stopped ({key}), started again by the player')
            try:
                os.remove(file.file)
            except OSError as e:
                logger.warning(f'{file} can not be removed: {e}')
        entry = self.pause_record.get('RestartGame')
        waiting = entry is not None and entry.reason == 'other_device' and entry.is_active()
        if waiting or key == 'other_device_stop':
            self.pause_record.end_wait('RestartGame', 'other_device')
            self.config.cross_set('RestartGame', 'Scheduler', 'NextRun', getnow())
            # The game runs, but it only shows the dialog: this restart is not left out
            self.skip_first_tasks.discard('RestartGame')

    def _guide_waits(self):
        """
        A task got stuck: if a guide of the game that only the player can go on with is on the screen, that is the
        error of the task, not the button it clicked in vain. One the game skips is out of the way for the rescue
        """
        if 'device' not in self.__dict__ or isinstance(self._task_error, (GuideWaitsError, OtherDeviceError)):
            return
        from tasks.base.guide import find_waiting_guide
        from tasks.base.ui import UI
        try:
            text = find_waiting_guide(getattr(self.device, 'image', None))
            if text:
                ui = UI(self.config, self.device)
                if ui.guide_may_skip(text) and ui.guide_skip():
                    return
        except SchedulerStop:
            raise
        except Exception as e:
            logger.warning(f'Last screenshot not checked for a guide: {type(e).__name__}: {e}')
            return
        if text:
            self._task_error = GuideWaitsError(text)
            logger.error(f'A guide of the game waits for the player: {text}')

    @staticmethod
    def _guide_line(lang, text):
        """
        Returns:
            str: The line of a message that quotes the guide
        """
        return notify.text(lang, f'引导写着：「{text}」', f'The guide says: "{text}"')

    def _rescue_game(self):
        """
        A task got stuck: most screens it can be stuck on have an X, a restart takes minutes

        Returns:
            bool: If the game is on page_main again and answers clicks, it needs no restart
        """
        if 'device' not in self.__dict__:
            return False
        from tasks.base.ui import UI
        try:
            self.device.stuck_record_clear()
            self.device.click_record_clear()
            return UI(self.config, self.device).ui_rescue_main()
        except SchedulerStop:
            raise
        except RequestHumanTakeover as e:
            logger.critical(e)
            self._save_client_check(e)
            raise SchedulerError from e
        except GameNotRunningError as e:
            # The dialog says why the task was stuck: the connection is gone, the servers are down
            logger.warning(f'Stuck because of: {e}')
            self._task_error = e
            return False
        except Exception as e:
            # Whatever goes wrong here, the restart comes next
            logger.warning(f'Rescue failed: {type(e).__name__}: {e}')
            return False

    @cached_property
    def history(self):
        return DayHistory(self.config)

    def _history_done(self, task, success, error, seconds=0.):
        """
        Keep the run for the daily report, and tell the player what waits for them. Never a reason to stop
        """
        try:
            row = self.history.task_done(task, success, error, seconds)
            box = row['level'].get('box')
            if box and len(box) == 2 and box[0] >= box[1]:
                self.history.tell('kibo_box_full', lambda: self._send_explained('need_you', explain('kibo_box_full')))
            if task == 'Shop' and (goods := self._event_shop_plan()):
                self.history.tell('event_shop_plan', lambda: self._send_explained(
                    'need_you', explain('event_shop_plan'), extra=('、'.join(goods),)))
            if task == 'Shop':
                self._tell_event_shop_locked()
            if task == 'Home' and (names := self._unstaffed()):
                self.history.tell('mine_unstaffed', lambda: self._send_explained(
                    'need_you', explain('mine_unstaffed'), extra=('、'.join(names),)))
        except Exception as e:
            logger.exception(e)

    def _event_shop_plan(self):
        """
        Returns:
            list[str]: What the event shop will buy, on the day of its first visit only (tasks/event/shop.py)
        """
        from tasks.event.record import event_records
        from tasks.shop.keywords import ShopGoods
        for record in event_records(self.config).values():
            if record.get('shop_seen') == server_day():
                return [f'{ShopGoods.find(ident).cn} x{count}' for ident, count in record.get('shop_plan') or []]
        return []

    def _tell_event_shop_locked(self):
        """
        Say once what unlocks the goods the event shop keeps its currency for (tasks/event/shop.py)
        """
        from tasks.event.record import event_record_set, event_records
        from tasks.shop.keywords import ShopGoods
        for event, record in event_records(self.config).items():
            told = record.get('shop_told') or []
            goods = [ShopGoods.find(ident) for ident in record.get('shop_locked') or [] if ident not in told]
            if goods and self._send_explained('need_you', explain('event_shop_locked'), extra=tuple(
                    f'{g.cn}: {g.unlock_text}' for g in goods)):
                event_record_set(self.config, event, shop_told=[*told, *(g.id for g in goods)])

    def _unstaffed(self):
        """
        Returns:
            list[str]: Mines and the like where no kibo worked at the check of today, see HomeLabour.labour_watch()
        """
        file = ConfigFile(self.config, 'labour')
        data = file.load() if file.exists() else {}
        return data.get('unstaffed') or [] if data.get('watched') == server_day() else []

    def _send_explained(self, event, reason, title='', extra=()):
        """
        Args:
            event (str): Key of module.notify.EVENTS
            reason (Explanation):
            title (str): Before the title of the reason, e.g. what stopped
            extra (tuple[str]): Lines after the reason

        Returns:
            bool: If sent
        """
        lang = notify.notify_lang(self.config)
        step = f'{notify.text(lang, "怎么办：", "What to do: ")}{reason.step(lang)}'
        return notify.send(self.config, event, f'{title}{reason.title(lang)}', [reason.cause(lang), step, *extra])

    """
    Pause of failing tasks, module/pause.py
    """

    @cached_property
    def pause_record(self):
        return PauseRecord(self.config_name)

    @cached_property
    def failure_streak(self):
        return FailureStreak()

    def _pause_failed_tasks(self):
        """
        Returns:
            bool: The setting 启用异常处理 (off: stop at the first error); a task run on its own has no scheduler to
                protect
        """
        return not getattr(self.config, 'single_task', False) and self.config.Error.HandleError

    def _pause_ended_by_player(self, task):
        """
        A paused task that starts before its time was started by the player (task_call() of other tasks leaves paused
        tasks alone, see Config.task_call): its record starts anew.
        """
        if task in RESTART_TASKS:
            return
        entry = self.pause_record.get(task)
        if entry is not None and entry.is_active():
            logger.info(f'Task `{task}` was paused until {entry.until.astimezone()}, run by the player')
            self.pause_record.clear(task)
            self._notify(self.notify_resume, entry)

    def _pause_ended_by_update(self):
        """
        Another version of APC may have fixed what failed: paused tasks are due again, once per start
        """
        if getattr(self, '_pause_version_checked', False):
            return
        self._pause_version_checked = True
        version = apc_version()
        if not version:
            return
        for task, entry in self.pause_record.load().items():
            if entry.version == version or task in RESTART_TASKS:
                continue
            logger.info(f'Task `{task}` failed with APC {entry.version}, now {version}: its record is cleared')
            self.pause_record.clear(task)
            if entry.is_active():
                next_run = self.config.cross_get(task, 'Scheduler', 'NextRun')
                # Moved by the player meanwhile: leave it there
                if next_run is not None and abs((next_run - entry.until).total_seconds()) < 1:
                    self.config.cross_set(task, 'Scheduler', 'NextRun', getnow())
                self._notify(self.notify_resume, entry)

    def _task_result(self, task, success, seconds):
        """
        Args:
            task (str):
            success (bool):
            seconds (float): How long the task ran

        Raises:
            SchedulerError: If the scheduler has to stop
        """
        if self._task_stopped and (task in RESTART_TASKS or BackendBridge().scheduler_stopping.is_set()):
            # Stopped by the player half way (e.g. in the queue of the cloud game): that says nothing about the task
            self._restarted = False
            return
        restarted, self._restarted = getattr(self, '_restarted', False), success and task in RESTART_TASKS
        if success:
            self._task_success(task)
            return
        if isinstance(self._task_error, OtherDeviceError):
            TaskRecord().clear_failure(task)
            if task in SPENDING_TASKS and seconds >= 10 and self._pause_failed_tasks():
                # Cut off while it bought: it rests like after any other cut
                self._pause_task(task, self._task_error)
            self._other_device(task, self._task_error, seconds)
            return
        if not self._pause_failed_tasks():
            return
        # The failures are counted here, upstream must not reach its limit
        TaskRecord().clear_failure(task)
        error = self._task_error
        if task in RESTART_TASKS:
            self._restart_failed(task, error, seconds)
            return
        if isinstance(error, (GameNotRunningError, EmulatorNotRunningError)) and seconds < 10 and not restarted:
            # The game was not running when the task started, that is no failure of the task
            return
        self._pause_task(task, error)
        if self.failure_streak.add(task):
            logger.critical(f'Nothing works any more, failed in a row: {self.failure_streak.tasks}')
            logger.critical('Request human takeover')
            raise SchedulerError

    def _pause_task(self, task, error):
        """
        Count the failure, the task rests if it is time for that
        """
        reset = self.config.servertime.get_next_update(RESET)
        weekly_reset = self.config.servertime.get_next_update(WEEKLY_RESET)
        entry = self.pause_record.fail(task, error, reset=reset, weekly_reset=weekly_reset)
        if entry.until is not None:
            logger.warning(f'Task `{task}` failed {entry.failures} times in a row ({entry.reason}), '
                           f'paused until {entry.until.astimezone()}, the other tasks go on')
            self.config.task_delay(target=entry.until, task=task)
            self._notify(self.notify_pause, entry)

    def _task_success(self, task):
        if task not in RESTART_TASKS:
            self.failure_streak.clear()
            restart = self.pause_record.get('RestartGame')
            if restart is not None and restart.reason == 'other_device' and task not in self.NO_DEVICE_TASKS:
                # The player had brought the game back before the start: the next login elsewhere is a new one
                self.pause_record.clear('RestartGame')
        entry = self.pause_record.clear(task)
        if entry is None or not entry.pauses and not getattr(self, '_restart_notified', None):
            return
        if task in RESTART_TASKS:
            self._restart_notified = set()
            logger.info(f'The game is back, it was away since {entry.since.astimezone()}')
            if 'maintenance' in entry.tries:
                # The compensation comes by mail, and new stocks with the new version
                self.config.task_call('Freebies', force_call=False)
                self.config.task_call('DataUpdate', force_call=False)
        else:
            logger.info(f'Task `{task}` works again after {entry.failures} failures')
        self._notify(self.notify_resume, entry)

    def _restart_failed(self, task, error, seconds):
        """
        Maintenance, no network, a client that hangs: nothing can run without the game, so nothing runs until the
        restart is tried again (12-17: the scheduler ended a minute after the maintenance began).
        """
        minutes = self.config.ErrorHandling.OtherDeviceMinutes if isinstance(error, OtherDeviceError) else None
        entry, give_up = self.pause_record.fail_restart(task, error, seconds=seconds, minutes=minutes)
        if give_up:
            logger.critical(f'{task} failed for hours, since {entry.since.astimezone()}: {error}')
            logger.critical('Request human takeover')
            self.pause_record.clear(task)
            if isinstance(error, GuideWaitsError):
                raise SchedulerError from NeedPlayerError('guide_stop', str(error))
            raise SchedulerError
        if not entry.is_active():
            return
        logger.warning(f'{task} failed {entry.failures} times in a row ({entry.reason}), '
                       f'try again at {entry.until.astimezone()}')
        self.config.task_delay(target=entry.until, task=task)
        # A single failed start is not worth a message, an outage that needs the player or takes long is. One message
        # for each kind: after a maintenance the game may still not start
        kind = entry.reason if entry.reason in WAIT_MINUTES else 'failure'
        told = getattr(self, '_restart_notified', None) or set()
        if kind not in told and (
                kind != 'failure' or (entry.until - getnow()).total_seconds() > 240):
            self._restart_notified = told | {kind}
            self._notify(self.notify_pause, entry)
        if isinstance(error, OtherDeviceError):
            self._other_device_wait(entry)
            self.config.task_call(task)
            return
        if isinstance(error, GuideWaitsError):
            self._guide_wait_over(entry)
            self.config.task_call(task)
            return
        while self._restart_wait(entry.until) and self._browser_in_use(error):
            # Look again without the restart task: its log would repeat every few minutes
            entry, _ = self.pause_record.fail_restart(task, error)
            self.config.cross_set(task, 'Scheduler', 'NextRun', entry.until)
            logger.info(f'The browser is still in use by another APC, look again at {entry.until.astimezone()}')
        self.config.task_call(task)

    def _guide_wait_over(self, entry):
        """
        A guide over the main screen: a restart brings it back and takes the game from a player who works through it.
        So as long as one stands the wait goes on. It ends when the screen shows something else, when the player runs
        RestartGame or changes what is done with such a guide.

        Args:
            entry (PauseEntry): Of RestartGame
        """
        minutes = entry.until - entry.last
        choice = self.config.ErrorHandling.FirstVisitGuide
        last = entry.detail
        while 1:
            if not self._restart_wait(entry.until):
                next_run = self.config.cross_get('RestartGame', 'Scheduler', 'NextRun')
                if next_run is not None and next_run <= getnow():
                    logger.info('RestartGame was started by the player')
                    return
                if self.config.ErrorHandling.FirstVisitGuide != choice:
                    return
                continue
            text, waits = self._guide_look(entry.detail)
            # One APC answers itself is only there while the player is at it
            if not text or not waits and text == last:
                logger.info('The guide is gone, restart the game')
                return
            last = text
            entry.until = getnow() + (minutes if waits else timedelta(minutes=GUIDE_LOOK_MINUTES))
            self.pause_record.put(entry)
            self.config.task_delay(target=entry.until, task='RestartGame')
            logger.info(f'A guide still stands, no restart, look again at {entry.until.astimezone()}: {text}')

    def _guide_look(self, detail):
        """
        Args:
            detail (str): Text of the guide that is waited for

        Returns:
            tuple[str, bool]: Text of the guide on the screen now, '' if there is none; and if it waits for the player
        """
        if 'device' not in self.__dict__:
            return '', False
        from tasks.base.guide import find_waiting_guide, guide_on_screen
        try:
            self.device.stuck_record_clear()
            image = self.device.screenshot()
            text = guide_on_screen(image)
            return text, bool(text) and (text[:200] == detail or bool(find_waiting_guide(image)))
        except SchedulerStop:
            raise
        except Exception as e:
            logger.warning(f'The game can not be looked at: {type(e).__name__}: {e}')
            return '', False

    def _other_device(self, task, error, seconds):
        """
        The player opened the game elsewhere. A restart logs in again and throws them out, so it comes later or when
        the player starts APC again, ErrorHandling.OtherDevice. After it RestartGame is due.

        Args:
            task (str): The task that found out
            error (OtherDeviceError):
            seconds (float): How long the task ran

        Raises:
            SchedulerError: If the scheduler has to stop
            SchedulerStop: If the player stops the scheduler
        """
        if 'device' in self.__dict__:
            # They show the dialog, after the wait it is no news
            self.device.dialog_deque.clear()
            self.device.screenshot_deque.clear()
        entry = self.pause_record.get('RestartGame')
        # An older one is about another login
        if task not in RESTART_TASKS and entry is not None and entry.reason == 'other_device' \
                and getnow() - entry.until < timedelta(minutes=OUTAGE_GAP_MINUTES):
            logger.info('Started by the player since the login on another device, log in again')
            return
        if not self._pause_failed_tasks():
            self._other_device_stop(error)
        self._other_device_check(error)
        self._restart_failed('RestartGame', error, seconds)

    def _other_device_check(self, error):
        """
        Raises:
            SchedulerError: If the player wants to start APC themselves
        """
        if self.config.ErrorHandling.OtherDevice == 'stop':
            self._other_device_stop(error)

    def _other_device_stop(self, error):
        """
        Raises:
            SchedulerError:
        """
        error = NeedPlayerError('other_device_stop', str(error))
        logger.critical(error)
        self._mark_stop(error)
        raise SchedulerError from error

    def _other_device_wait(self, entry):
        """
        A changed setting is no reason to log in early, unless it is about this wait or the player runs RestartGame

        Args:
            entry (PauseEntry): Of RestartGame
        """
        while not self._restart_wait(entry.until):
            self._other_device_check(entry.detail)
            next_run = self.config.cross_get('RestartGame', 'Scheduler', 'NextRun')
            if next_run is not None and next_run <= getnow():
                logger.info('RestartGame was started by the player')
                return
            until = entry.last + timedelta(minutes=self.config.ErrorHandling.OtherDeviceMinutes)
            if until != entry.until:
                entry.until = until
                self.pause_record.put(entry)
                self.config.task_delay(target=until, task='RestartGame')
                logger.info(f'Log in again at {until.astimezone()}')

    def _browser_in_use(self, error):
        """
        Returns:
            bool: If the last start failed because another APC uses the browser, and it still does
        """
        return isinstance(error, BrowserInUseError) and self.device.browser_in_use()

    def _restart_wait(self, until):
        """
        Wait like _wait_future() between two tasks.

        Returns:
            bool: True if waited to the end, False if the player changed the config

        Raises:
            SchedulerStop: If the player stops the scheduler
        """
        self._on_idle()
        self.config.release()
        watcher = ConfigWatcher(self.config_name).init()
        backend = BackendBridge()
        backend.send_worker_state('scheduler-waiting')
        count = 0
        reached = True
        while getnow() <= until:
            if backend.scheduler_stopping.wait(timeout=0.5):
                logger.info('SchedulerStop: backend request scheduler-stopping')
                raise SchedulerStop
            count += 1
            if count % 10 == 0 and watcher.is_modified():
                reached = False
                break
        backend.send_worker_state('running')
        self.config.init_task()
        return reached

    @staticmethod
    def _notify(hook, entry):
        """
        A notification that fails is no reason to stop
        """
        try:
            hook(entry)
        except Exception as e:
            logger.exception(e)

    def notify_pause(self, entry):
        """
        A task was paused, or the game can not be started (task RestartGame), see module/pause.py

        Args:
            entry (PauseEntry):
        """
        reason = explain(entry.reason)
        logger.warning(f'{task_name(entry.task)}：{reason.title()}。{reason.cause()}。{reason.step()}')
        if entry.reason == 'guide_waits':
            logger.warning(self._guide_line(LANGS[0], entry.detail))
        if entry.pauses > 1:
            # Told at the first pause, the daily report has the rest
            return
        lang = notify.notify_lang(self.config)
        clock = entry.until.astimezone().strftime('%H:%M')
        if entry.reason == 'other_device' and entry.task in RESTART_TASKS:
            title = ''
            later = notify.text(lang, f'{clock} 登录回来', f'Logs in again at {clock}')
        elif entry.task in RESTART_TASKS:
            title = notify.text(lang, '游戏进不去：', 'The game can not be entered: ')
            later = notify.text(lang, f'{clock} 再试，好了会告诉你',
                                f'Tried again at {clock}, you are told when it is back')
        else:
            name = task_name(entry.task, lang)
            title = notify.text(lang, f'「{name}」暂停：', f'{name} paused: ')
            later = notify.text(lang, f'其他任务照常运行，{clock} 再试这个任务',
                                f'The other tasks go on, this one is tried again at {clock}')
        extra = (self._guide_line(lang, entry.detail), later) if entry.reason == 'guide_waits' else (later,)
        self._send_explained('pause', reason, title=title, extra=extra)

    def notify_resume(self, entry):
        """
        The pause of a task ended

        Args:
            entry (PauseEntry): As it was while the task rested
        """
        logger.info(f'Resumed: {entry}')
        if entry.task not in RESTART_TASKS:
            return
        lang = notify.notify_lang(self.config)
        notify.send(self.config, 'pause', notify.text(lang, '游戏恢复了', 'The game is back'),
                    [notify.text(lang, 'APC 已经继续运行', 'APC goes on')])

    def _save_error_log(self):
        """
        As upstream, with masked screenshots, and a log that says which APC wrote it and opens with every unzip
        """
        if 'device' not in self.__dict__ or not self.config.Error.SaveError:
            return
        path = f'log/error/{datetime.now():%Y-%m-%d_%H-%M-%S-%f}_{self.config_name}.zip'
        logger.warning(f'Saving error: {path}')
        # Before they are masked: the log has to lose the nickname as well. A page may just fade in on another frame
        plates = [learn_from_plate(data['image']) for data in self.device.screenshot_deque]
        for data in self.device.screenshot_deque:
            data['image'] = privacy_mask(data['image'], plates=any(plates))
        with ErrorZip(env.PROJECT_ROOT.joinpath(path), error_header(self.config)) as archive:
            archive.add_log(logger._writer.file)
            for file, image in self.device.screenshot_deque_iter():
                archive.add_image(image, file)

    def _task_loop(self):
        self._started_by_player()
        self._pause_ended_by_update()
        try:
            return super()._task_loop()
        except SchedulerError as e:
            # The scheduler is going to stop and wait for the user, tell them
            self.notify_error(e.__cause__ or e.__context__)
            raise

    def _stop_reason(self, error):
        """
        Args:
            error (BaseException | None): What the SchedulerError was raised from

        Returns:
            Explanation:
        """
        if isinstance(error, TaskRecordError):
            # Upstream counted the failures of a task, the last one says why
            error = None
        if error is None and len(self.failure_streak.tasks) >= STOP_FAILURES:
            return explain('nothing_works')
        return explain(error or getattr(self, '_task_error', None))

    def notify_error(self, error=None):
        """
        The scheduler stops: say so in the log and to the player's phone.

        Args:
            error (BaseException | None): The reason
        """
        try:
            reason = self._stop_reason(error)
            task = self.config.task
            for lang in LANGS:
                # The now running card of the overview reads these lines, deploy/patches/0027
                logger.critical(f'Scheduler stopped [{lang}]: '
                                f'{reason.title(lang)} | {reason.cause(lang)} | {reason.step(lang)}')
            if error is not None and task and not isinstance(error, TaskRecordError):
                self._history_done(task, False, error)
            lang = notify.notify_lang(self.config)
            where = task_name(task, lang) if task else ''
            self._send_explained(
                'stop', reason, title=notify.text(lang, 'APC 停了：', 'APC stopped: '),
                extra=(notify.text(lang, f'停在：{where}', f'Stopped at: {where}'),) if where else ())
        except Exception as e:
            logger.exception(e)
