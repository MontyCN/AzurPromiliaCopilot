"""Who holds the browser profile: stale locks, browsers left behind, a second APC (launch failure of 12-22)."""
import json
import os
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

import psutil
import pytest

import module.device.browser as browser
from module.device.browser import ChromiumProcess, cleanup_profile_processes
from module.exception import BrowserInUseError, GameNotRunningError

posix_only = pytest.mark.skipif(os.name == 'nt', reason='SingletonLock is the lock on POSIX')

# Stands for Chromium: only its command line matters
SLEEP = 'import time; time.sleep(120)'
# Stands for APC: starts a browser on the profile argv[1], notes it with the role argv[2], prints its pid
APC = f'''
import subprocess, sys, time
from module.device import browser
proc = subprocess.Popen([sys.executable, '-c', {SLEEP!r}, '--user-data-dir=' + sys.argv[1]], start_new_session=True,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
if sys.argv[2] != 'none':
    browser._write_tracked_pid(sys.argv[1], proc.pid)
    browser._write_owner_record(sys.argv[1], proc.pid, sys.argv[2])
print(proc.pid, flush=True)
time.sleep(120)
'''


def lock(profile, pid):
    os.symlink(f'somehost-{pid}', os.path.join(profile, 'SingletonLock'))
    os.symlink('123', os.path.join(profile, 'SingletonCookie'))


def locked(profile):
    return os.path.lexists(os.path.join(profile, 'SingletonLock'))


def wait_gone(pid, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not browser._is_pid_alive(pid):
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def profile(tmp_path):
    path = tmp_path / 'profile'
    path.mkdir()
    return str(path)


@pytest.fixture
def apc(profile):
    """Start another APC with a browser on the profile, returns (its process, pid of the browser)"""
    started = []

    def start(role='game'):
        proc = subprocess.Popen([sys.executable, '-c', APC, profile, role], stdout=subprocess.PIPE, text=True)
        pid = int(proc.stdout.readline())
        started.append((proc, pid))
        return proc, pid

    yield start
    for proc, pid in started:
        proc.kill()
        proc.wait()
        proc.stdout.close()
        try:
            psutil.Process(pid).kill()
        except psutil.Error:
            pass


@posix_only
class TestProfileLock:
    def test_pid_is_gone(self, profile):
        proc = subprocess.Popen([sys.executable, '-c', ''])
        proc.wait()
        lock(profile, proc.pid)
        cleanup_profile_processes(profile)
        assert not locked(profile)
        assert not os.path.lexists(os.path.join(profile, 'SingletonCookie'))

    def test_pid_went_to_another_program(self, profile):
        lock(profile, os.getpid())
        cleanup_profile_processes(profile)
        assert not locked(profile)

    def test_browser_of_another_profile_is_left_alone(self, profile):
        other = subprocess.Popen([sys.executable, '-c', SLEEP, f'--user-data-dir={profile}2'])
        try:
            lock(profile, other.pid)
            cleanup_profile_processes(profile)
            assert not locked(profile)
            assert other.poll() is None
        finally:
            other.kill()
            other.wait()

    @pytest.mark.parametrize('role', ['game', 'none'])
    def test_browser_left_behind_is_closed(self, profile, apc, role):
        """Its APC was killed. 'none': no note about it is left, only the lock of Chromium knows it, as on 12-22"""
        proc, pid = apc(role)
        lock(profile, pid)
        proc.kill()
        proc.wait()
        assert browser._is_pid_alive(pid)
        cleanup_profile_processes(profile)
        assert wait_gone(pid, timeout=1)
        assert not locked(profile)

    @pytest.mark.parametrize('role', ['game', 'none'])
    def test_browser_of_a_running_apc_is_left_alone(self, profile, apc, role):
        proc, pid = apc(role)
        lock(profile, pid)
        with pytest.raises(BrowserInUseError, match=str(proc.pid)):
            cleanup_profile_processes(profile)
        assert browser._is_pid_alive(pid)
        assert proc.poll() is None
        assert locked(profile)

    def test_login_window_is_taken_over(self, profile, apc):
        proc, pid = apc('login')
        lock(profile, pid)
        cleanup_profile_processes(profile)
        assert wait_gone(pid, timeout=1)
        assert proc.poll() is None

    def test_stop_keeps_the_notes_of_another_apc(self, profile, apc):
        _, pid = apc()
        mine = ChromiumProcess('/bin/chrome', profile)
        mine.proc = SimpleNamespace(pid=pid + 1, poll=lambda: 0)
        mine.stop()
        assert browser._read_tracked_pid(profile) == pid
        assert browser._read_owner_record(profile)['browser'] == pid


class TestLaunch:
    def start(self, monkeypatch, profile, errors):
        """Launches that fail with `errors` one after the other, then one that works"""
        calls = []

        def launch(self, timeout):
            calls.append('launch')
            if errors:
                raise errors.pop(0)
            return 'ws://ok'

        monkeypatch.setattr(browser, 'cleanup_profile_processes', lambda path: calls.append('cleanup'))
        monkeypatch.setattr(ChromiumProcess, '_launch', launch)
        return ChromiumProcess('/bin/chrome', profile), calls

    def test_lock_error_is_cleaned_up_and_launched_again(self, monkeypatch, profile):
        error = RuntimeError('Chromium exited unexpectedly during startup (code=21); stderr: '
                             '[1:1:1222/080937.227205:ERROR:chrome/browser/process_singleton_posix.cc:349] '
                             'Failed to create /profile/SingletonLock: File exists (17)')
        proc, calls = self.start(monkeypatch, profile, [error])
        assert proc.start() == 'ws://ok'
        assert calls == ['cleanup', 'launch', 'cleanup', 'launch']

    def test_other_errors_are_not_repeated(self, monkeypatch, profile):
        proc, calls = self.start(monkeypatch, profile, [RuntimeError('Chromium exited (code=127)')])
        with pytest.raises(RuntimeError):
            proc.start()
        assert calls == ['cleanup', 'launch']

    @pytest.mark.parametrize('error, launches', [
        (RuntimeError('Chromium exited unexpectedly during startup (code=1)'), 2),
        (TimeoutError('Timed out waiting for Chromium CDP'), 2),
        (BrowserInUseError('in use'), 1),
    ])
    def test_device_reports_the_game_as_not_running(self, monkeypatch, tmp_path, error, launches):
        """The scheduler waits and tries again instead of stopping"""
        import threading

        import module.device.cloud_web as cloud_web
        started = []

        class Browser:
            def __init__(self, **kwargs):
                started.append(kwargs['browser_path'])

            def start(self, timeout):
                raise error

        monkeypatch.setattr(cloud_web, 'ChromiumProcess', Browser)
        device = object.__new__(cloud_web.CloudWebDevice)
        device.config = SimpleNamespace(config_name='template')
        device._cdp_lock = threading.Lock()
        device._browser = device._cdp = None
        device._browser_candidates = ['/bin/chrome', '/bin/msedge']
        device._profile_dir = str(tmp_path)
        with pytest.raises(GameNotRunningError):
            device._ensure_browser()
        assert len(started) == launches


@posix_only
class TestExit:
    # A process that has started a browser: Popen and the CDP port are replaced, the rest is the real start()
    SCRIPT = f'''
import sys, time
from module.device import browser
browser.ChromiumProcess._build_args = lambda self: [
    sys.executable, '-c', {SLEEP!r}, '--user-data-dir=' + self.profile_dir]
browser.ChromiumProcess.wait_page_ws_url = lambda self, timeout: 'ws://ok'
proc = browser.ChromiumProcess('/bin/chrome', sys.argv[1])
proc.start()
print('PID', proc.proc.pid, flush=True)
if sys.argv[2] == 'wait':
    time.sleep(120)
elif sys.argv[2] == 'error':
    raise ValueError
'''

    def run(self, profile, mode):
        return subprocess.Popen([sys.executable, '-c', self.SCRIPT, profile, mode], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True)

    @staticmethod
    def read_pid(proc):
        # The log goes to stdout too
        for line in proc.stdout:
            if line.startswith('PID '):
                return int(line.split()[1])
        raise AssertionError('No browser was started')

    @pytest.mark.parametrize('mode', ['return', 'error'])
    def test_process_ends(self, profile, mode):
        with self.run(profile, mode) as proc:
            pid = self.read_pid(proc)
            proc.wait(timeout=60)
        assert wait_gone(pid)
        assert not os.path.exists(os.path.join(profile, browser.BROWSER_OWNER_FILE))

    @pytest.mark.parametrize('signum', [signal.SIGTERM, getattr(signal, 'SIGHUP', signal.SIGTERM), signal.SIGINT])
    def test_process_is_ended_by_a_signal(self, profile, signum):
        with self.run(profile, 'wait') as proc:
            pid = self.read_pid(proc)
            proc.send_signal(signum)
            proc.wait(timeout=60)
        assert proc.returncode == -signum
        assert wait_gone(pid)

    def test_owner_record(self, profile):
        with self.run(profile, 'wait') as proc:
            pid = self.read_pid(proc)
            with open(os.path.join(profile, browser.BROWSER_OWNER_FILE), encoding='utf-8') as f:
                record = json.load(f)
            assert (record['browser'], record['owner'], record['role']) == (pid, proc.pid, 'game')
            proc.kill()
            proc.wait()
        # Killed outright, nothing could close the browser: the next start does
        assert browser._is_pid_alive(pid)
        cleanup_profile_processes(profile)
        assert wait_gone(pid, timeout=1)


@posix_only
def test_look_at_the_profile_changes_nothing(profile, apc):
    assert not browser.is_profile_in_use(profile)
    proc, pid = apc('game')
    lock(profile, pid)
    assert browser.is_profile_in_use(profile)
    proc.kill()
    proc.wait()
    assert not browser.is_profile_in_use(profile)
    assert browser._is_pid_alive(pid)
    assert locked(profile)
