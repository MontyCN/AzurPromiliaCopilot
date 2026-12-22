"""What the scheduler tells the player when it stops, pauses a task or goes on, and what it keeps for the report"""
import re
from datetime import timedelta
from types import SimpleNamespace

import pytest
from alasio.base.scheduler.scheduler import AlasioScheduler, SchedulerError
from alasio.base.scheduler.task_record import TaskRecordError
from alasio.base.timer import getnow

from module.exception import GameMaintenanceError, GameNotRunningError, GameStuckError, GuideWaitsError, NeedPlayerError
from module.explain import LANGS, explain
from module.main import Scheduler
from module.pause import PauseEntry
from tests.scheduler import test_pause
from tests.scheduler.test_pause import TaskScheduler, stuck

project = test_pause.project


class Told(TaskScheduler):
    """The hooks of the real scheduler, the messages stay here"""
    notify_pause = Scheduler.notify_pause
    notify_resume = Scheduler.notify_resume


@pytest.fixture
def sent(monkeypatch):
    out = []

    def send(config, event, title, lines):
        out.append((event, title, list(lines)))
        return True

    monkeypatch.setattr('module.notify.send', send)
    return out


@pytest.fixture
def scheduler(sent):
    return Told()


class TestPause:
    def test_guide_is_quoted_at_the_first_pause(self, scheduler, sent):
        scheduler.errors['Dungeon'] = [GuideWaitsError('点击观测一次')]
        assert scheduler._run_task('Dungeon') is False
        (event, title, lines), = sent
        assert event == 'pause' and '新手引导' in title
        assert '引导写着：「点击观测一次」' in lines
        # No second try: the guide is still there
        assert test_pause.minutes(scheduler, 'Dungeon') == 30

    def test_task_stuck_under_a_guide(self, scheduler, sent, monkeypatch):
        monkeypatch.setattr('tasks.base.guide.find_waiting_guide', lambda image: '点击观测一次')
        scheduler.config.ErrorHandling = SimpleNamespace(FirstVisitGuide='stop')
        monkeypatch.setattr(scheduler, '_rescue_game', lambda: pytest.fail('no X answers under a guide'))
        scheduler.errors['Dungeon'] = stuck(1)
        assert scheduler._run_task('Dungeon') is False
        assert scheduler.pause_record.get('Dungeon').reason == 'guide_waits'
        assert '引导写着：「点击观测一次」' in sent[0][2]

    def test_guide_is_skipped_for_a_stuck_task(self, scheduler, sent, monkeypatch):
        monkeypatch.setattr('tasks.base.guide.find_waiting_guide', lambda image: '点击观测一次')
        monkeypatch.setattr('tasks.base.ui.UI.guide_skip', lambda self: True)
        monkeypatch.setattr(scheduler, '_rescue_game', lambda: True)
        scheduler.config.ErrorHandling = SimpleNamespace(FirstVisitGuide='skip')
        scheduler.errors['Dungeon'] = stuck(1)
        assert scheduler._run_task('Dungeon') is False
        # tried again at once, the guide does not come back
        assert scheduler.pause_record.get('Dungeon').reason == 'stuck'
        assert 'Dungeon' not in scheduler.config.next_run and sent == []

    def test_guide_over_the_main_screen_restarts_a_few_times_only(self, scheduler, sent):
        scheduler.config.ErrorHandling = SimpleNamespace(FirstVisitGuide='stop')
        scheduler._guide_look = lambda detail: ('', False)
        scheduler.errors['RestartGame'] = [GuideWaitsError('点击观测') for _ in range(4)]
        for _ in range(3):
            scheduler._run_task('RestartGame')
        assert scheduler.waits == [10, 30, 60]
        assert len(sent) == 1 and '引导写着：「点击观测」' in sent[0][2]
        with pytest.raises(SchedulerError) as e:
            scheduler._run_task('RestartGame')
        assert e.value.__cause__.key == 'guide_stop'
        # the next start counts anew
        assert scheduler.pause_record.get('RestartGame') is None

    def test_no_restart_while_the_guide_stands(self, scheduler, monkeypatch):
        scheduler.config.ErrorHandling = SimpleNamespace(FirstVisitGuide='stop')
        shown = ['点击观测'] * 50 + ['点击返回按钮', 'talk', '点击关闭按钮', '点击关闭按钮']
        scheduler.device.stuck_record_clear = lambda: None
        scheduler.device.screenshot = lambda: shown.pop(0)
        monkeypatch.setattr('tasks.base.guide.guide_on_screen', lambda image: image)
        monkeypatch.setattr('tasks.base.guide.find_waiting_guide', lambda image: '')
        scheduler.errors['RestartGame'] = [GuideWaitsError('点击观测')]
        assert scheduler._run_task('RestartGame') is False
        # it waits while the player goes on with it, a step nobody takes for two looks is for APC
        assert scheduler.waits == [10] * 51 + [2] * 3 and shown == []
        assert scheduler.pause_record.get('RestartGame').tries == {'guide_waits': 1}

    @pytest.mark.parametrize('change', ('restart', 'skip', 'other'))
    def test_player_ends_the_wait_for_a_guide(self, scheduler, monkeypatch, change):
        scheduler.config.ErrorHandling = SimpleNamespace(FirstVisitGuide='stop')
        waits, looks = [], []

        def wait(until):
            waits.append(until)
            if len(waits) > 1:
                return True
            if change == 'restart':
                scheduler.config.next_run['RestartGame'] = getnow()
            elif change == 'skip':
                scheduler.config.ErrorHandling = SimpleNamespace(FirstVisitGuide='skip')
            return False

        monkeypatch.setattr(scheduler, '_restart_wait', wait)
        monkeypatch.setattr(scheduler, '_guide_look', lambda detail: looks.append(1) or ('', False))
        scheduler.errors['RestartGame'] = [GuideWaitsError('点击观测')]
        scheduler._run_task('RestartGame')
        # another setting is no reason to look or to restart early
        assert (len(waits), len(looks)) == ((2, 1) if change == 'other' else (1, 0))

    def test_game_that_can_not_be_looked_at(self, scheduler):
        assert scheduler._guide_look('点击观测') == ('', False)

    def test_only_the_first_pause_of_a_row_is_sent(self, scheduler, sent):
        scheduler.errors['Dungeon'] = stuck(4)
        for _ in range(4):
            scheduler._run_task('Dungeon')
            scheduler._run_task('Gather')
            entry = scheduler.pause_record.get('Dungeon')
            if entry.pauses:
                # The pause is over, else this is a run by the player and starts a new row
                entry.until = getnow() - timedelta(seconds=1)
                scheduler.pause_record.save({'Dungeon': entry})
        assert entry.pauses > 1
        assert [event for event, _, _ in sent] == ['pause']
        _, title, lines = sent[0]
        assert title.startswith('「') and '暂停' in title and 'Dungeon' not in title
        assert '怎么办' in lines[1] and '再试这个任务' in lines[2]

    def test_a_game_that_is_back_is_told(self, scheduler, sent):
        scheduler.errors['RestartGame'] = [GameMaintenanceError('维护')]
        scheduler._run_task('RestartGame')
        scheduler._run_task('RestartGame')
        assert [(event, title) for event, title, _ in sent] == [
            ('pause', '游戏进不去：游戏正在维护'), ('pause', '游戏恢复了')]

    def test_a_task_that_works_again_is_not_told(self, scheduler, sent):
        now = getnow()
        scheduler.notify_resume(PauseEntry(task='Dungeon', reason='stuck', since=now, until=now + timedelta(hours=1)))
        assert sent == []


class TestStop:
    def stop(self, monkeypatch, scheduler, cause):
        def loop(self):
            raise SchedulerError from cause

        monkeypatch.setattr(AlasioScheduler, '_task_loop', loop)
        scheduler.config.task = 'Dungeon'
        with pytest.raises(SchedulerError):
            scheduler._task_loop()

    def test_the_reason_is_sent(self, monkeypatch, scheduler, sent):
        self.stop(monkeypatch, scheduler, NeedPlayerError('no_device'))
        (event, title, lines), = sent
        assert (event, title) == ('stop', 'APC 停了：没找到模拟器')
        assert '模拟器' in lines[1] and lines[2].startswith('停在：')
        assert scheduler.history.today()['tasks']['Dungeon']['error'] == 'no_device'

    def test_the_card_of_the_overview_gets_a_line_per_language(self, monkeypatch, scheduler, sent):
        """The rule is STOP in nowRunning.ts, deploy/patches/0027-frontend-stop-reason.patch"""
        lines = []
        monkeypatch.setattr('module.main.logger.critical', lines.append)
        self.stop(monkeypatch, scheduler, NeedPlayerError('no_device'))
        found = [re.fullmatch(r'Scheduler stopped \[([A-Za-z-]+)\]: (.+)', line) for line in lines]
        reason = explain('no_device')
        assert {m[1]: m[2].split(' | ') for m in found} == {
            lang: [reason.title(lang), reason.cause(lang), reason.step(lang)] for lang in LANGS}

    def test_nothing_works(self, monkeypatch, scheduler, sent):
        scheduler.failure_streak.tasks[:] = ['Dungeon', 'Gather', 'Chest', 'Dungeon', 'Gather']
        self.stop(monkeypatch, scheduler, None)
        assert sent[0][1] == f'APC 停了：{scheduler._stop_reason(None).title()}'
        assert scheduler._stop_reason(None).key == 'nothing_works'

    def test_limit_of_upstream_names_the_last_failure(self, scheduler):
        scheduler._task_error = GameNotRunningError('')
        assert scheduler._stop_reason(TaskRecordError('3 times')).key == 'game_not_running'

    def test_a_failing_message_does_not_hide_the_stop(self, monkeypatch, scheduler):
        def send(*args):
            raise OSError('no network')

        monkeypatch.setattr('module.notify.send', send)
        self.stop(monkeypatch, scheduler, GameStuckError('Wait too long'))


class TestHistory:
    def test_runs_are_counted(self, scheduler):
        scheduler.errors['Dungeon'] = stuck(1)
        scheduler._run_task('Dungeon')
        assert scheduler.history.today()['tasks']['Dungeon']['error'] == 'stuck'
        scheduler._run_task('Dungeon')
        row = scheduler.history.today()['tasks']['Dungeon']
        assert (row['runs'], row['failed'], row['error']) == (2, 1, '')

    def test_a_full_box_is_told_once_a_day(self, monkeypatch, scheduler, sent):
        box = SimpleNamespace(fill=[600, 600])
        monkeypatch.setattr(scheduler.history, 'task_done', lambda *args: {'level': {'box': box.fill}})
        for _ in range(3):
            scheduler._run_task('Gather')
        assert [event for event, _, _ in sent] == ['need_you']

    def test_the_first_list_of_an_event_shop_is_told(self, monkeypatch, scheduler, sent):
        from module.base.server_day import server_day
        records = {'10001': {'shop_seen': server_day(), 'shop_plan': [[1001515, 10], [1001514, 4]]}}
        monkeypatch.setattr('tasks.event.record.event_records', lambda config: records)
        monkeypatch.setattr(scheduler.history, 'task_done', lambda *args: {'level': {}})
        for _ in range(2):
            scheduler._history_done('Shop', True, None)
        assert [event for event, _, _ in sent] == ['need_you']
        assert sent[0][2][-1] == '传奇星赐启辉礼盒 x10、永耀之星辰·煌 x4'
        records['10001']['shop_seen'] = '2026-01-01'
        assert scheduler._event_shop_plan() == []

    def test_locked_goods_of_an_event_shop_are_told_once(self, monkeypatch, scheduler, sent):
        records = {'10001': {'shop_locked': [1001513]}}
        monkeypatch.setattr('tasks.event.record.event_records', lambda config: records)
        monkeypatch.setattr('tasks.event.record.event_record_set',
                            lambda config, event, **values: records[event].update(values))
        monkeypatch.setattr(scheduler.history, 'task_done', lambda *args: {'level': {}})
        for _ in range(2):
            scheduler._history_done('Shop', True, None)
        assert [event for event, _, _ in sent] == ['need_you']
        assert sent[0][2][-1] == '青华幼狐的回响: 花会缘结之约4种结局'
        assert records['10001']['shop_told'] == [1001513]

    def test_an_empty_mine_is_told_once_a_day(self, monkeypatch, scheduler, sent):
        from module.base.server_day import server_day
        data = {'unstaffed': ['空铁矿场', '林果园'], 'watched': server_day()}
        monkeypatch.setattr('module.main.ConfigFile', lambda config, name: SimpleNamespace(
            exists=lambda: name == 'labour', load=lambda: data))
        monkeypatch.setattr(scheduler.history, 'task_done', lambda *args: {'level': {}})
        scheduler._history_done('Gather', True, None)
        assert sent == []
        for _ in range(3):
            scheduler._history_done('Home', True, None)
        assert [event for event, _, _ in sent] == ['need_you']
        assert sent[0][2][-1] == '空铁矿场、林果园'
        # the check of another day says nothing about today
        data['watched'] = '2026-01-01'
        assert scheduler._unstaffed() == []

    def test_history_is_no_reason_to_stop(self, monkeypatch, scheduler):
        def broken(*args):
            raise OSError('disk full')

        monkeypatch.setattr(scheduler.history, 'task_done', broken)
        assert scheduler._run_task('Gather') is True
