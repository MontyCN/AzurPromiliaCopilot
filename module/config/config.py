from alasio.backend.worker.bridge import BackendBridge
from alasio.backend.worker.event import ConfigEvent
from alasio.base.servertime import ServerTime
from alasio.ext.cache import cached_property
from alasio.logger import logger

from module.config._index.config_generated import ConfigGenerated
from module.config.redirect import config_redirect


class Config(ConfigGenerated):
    # Configs whose moved groups were carried over in this process, see module/config/redirect.py
    _redirected = set()
    # module.turns.Turn of the open-ended task that runs now, set by the scheduler
    turn = None

    @cached_property
    def servertime(self):
        """
        The CN server runs on UTC+8, the day resets at 04:00
        """
        return ServerTime(8)

    def init_task(self, task=None):
        # Values of groups that moved to another task are carried over before the rows are read, once
        if not self._config_cached and self.config_name not in Config._redirected:
            Config._redirected.add(self.config_name)
            config_redirect(self)
        # The scheduler caches every (task, 'Scheduler') group while it picks the next task,
        # and init_task() skips cached keys, so a task that starts without waiting would get
        # an unbound default `config.Scheduler`. Drop the cache to bind it properly.
        with self._lock:
            self._dict_group.pop((task or self.task, 'Scheduler'), None)
        super().init_task(task)

    def get_task_schedule(self):
        """
        As upstream, with the open-ended tasks that are due sorted by turn, see module/turns.py
        """
        from module.turns import sort_turns
        with self._lock:
            self.config_cache()
            for task, _ in self.mod.iter_task_scheduler_group():
                self._cross_get_group(task, 'Scheduler')
            pending_task, waiting_task = self.mod.get_task_schedule(
                self.config_name, dict_row=self._dict_row, dict_group=self._dict_group)
        pending_task = sort_turns(self, pending_task, turn=self.turn)
        backend = BackendBridge()
        if backend.inited:
            backend.send(ConfigEvent(t='TaskQueue', v={'pending': pending_task, 'waiting': waiting_task}))
        return pending_task, waiting_task

    def task_call(self, task, force_call=True):
        """
        A task that rests after failures is not called by other tasks, see module/pause.py. The player runs it earlier
        through the GUI, which writes its NextRun and does not come here.
        """
        from module.pause import RESTART_TASKS, PauseRecord
        if task not in RESTART_TASKS:
            entry = PauseRecord(self).get(task)
            if entry is not None and entry.is_active():
                logger.info(f'Task call: {task} (skipped, paused until {entry.until.astimezone()})')
                return False
        return super().task_call(task, force_call=force_call)
