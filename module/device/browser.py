"""
Cross-platform Chromium discovery, persistent cloud profile storage, and browser process management.
Zero external browser-driver packages required: APC drives Chrome / Edge / Chromium over local CDP.
"""
import atexit
import ctypes
import glob
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request

import psutil
from alasio.ext import env
from alasio.logger import logger

from module.exception import BrowserInUseError, NeedPlayerError

SESSION_META_FILE = 'session_meta.json'
BROWSER_PID_FILE = 'apc_browser.pid'
BROWSER_OWNER_FILE = 'apc_browser_owner.json'
BROWSER_STDERR_FILE = 'chromium_stderr.log'

# Chromium / Electron env vars inherited from the Electron shell that can interfere with a child browser
_STRIP_CHILD_ENV_EXACT = frozenset({
    'ELECTRON_RUN_AS_NODE',
    'ELECTRON_NO_ASAR',
    'ELECTRON_ENABLE_LOGGING',
    'ELECTRON_ENABLE_STACK_DUMPING',
    'NODE_OPTIONS',
    'CHROME_CRASHPAD_PIPE_NAME',
    'CHROME_HEADLESS',
    'CHROME_DESKTOP',
    'CHROME_WRAPPER',
    'GOOGLE_API_KEY',
    'GOOGLE_DEFAULT_CLIENT_ID',
    'GOOGLE_DEFAULT_CLIENT_SECRET',
})


def _safe_config_name(config_name: str) -> str:
    name = re.sub(r'[^A-Za-z0-9._-]+', '_', (config_name or 'apc').strip())
    return name.strip('._') or 'apc'


def cloud_profile_dir(config_name: str) -> str:
    """
    Persistent Chromium user-data-dir for one APC config.
    Stored under `<project_root>/config/cloud_profile/<config_name>` (gitignored, preserved across updates).
    """
    root = str(env.PROJECT_ROOT) if getattr(env, 'PROJECT_ROOT', None) else os.getcwd()
    raw = os.path.join(root, 'config', 'cloud_profile', _safe_config_name(config_name))
    path = os.path.normpath(os.path.abspath(raw))
    os.makedirs(path, exist_ok=True)
    return path


def session_meta_path(config_name: str) -> str:
    return os.path.join(cloud_profile_dir(config_name), SESSION_META_FILE)


def read_session_meta(config_name: str) -> dict:
    """
    Read non-secret cloud session summary metadata for UI display (never stores raw auth tokens).
    """
    path = session_meta_path(config_name)
    if not os.path.isfile(path):
        return {'logged_in': False}
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError) as e:
        logger.warning(f'Failed to read cloud session meta {path}: {e}')
    return {'logged_in': False}


def write_session_meta(config_name: str, data: dict) -> None:
    """
    Atomically write non-secret cloud session summary metadata.
    """
    path = session_meta_path(config_name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f'{path}.tmp.{os.getpid()}'
    payload = dict(data)
    payload.setdefault('updated_at', int(time.time()))
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def clear_session_profile(config_name: str) -> None:
    """
    Remove all persisted cloud credentials and browser profile files for `config_name`.
    """
    path = cloud_profile_dir(config_name)
    cleanup_profile_processes(path)
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path, exist_ok=True)


def _playwright_chromium_candidates() -> list[str]:
    """
    Also find Playwright-installed Chromium if the user (or a headless Linux server) has it cached.
    """
    roots = []
    env_path = os.environ.get('PLAYWRIGHT_BROWSERS_PATH')
    if env_path:
        roots.append(env_path)
    home = os.path.expanduser('~')
    system = platform.system()
    if system == 'Windows':
        local_app = os.environ.get('LOCALAPPDATA', '')
        if local_app:
            roots.append(os.path.join(local_app, 'ms-playwright'))
    elif system == 'Darwin':
        roots.append(os.path.join(home, 'Library', 'Caches', 'ms-playwright'))
    else:
        roots.append(os.path.join(home, '.cache', 'ms-playwright'))

    patterns = {
        'Windows': ['chromium-*/chrome-win*/chrome.exe'],
        'Darwin': [
            'chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium',
            'chromium-*/chrome-mac*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing',
        ],
    }.get(system, ['chromium-*/chrome-linux*/chrome'])

    found = []
    for root in roots:
        if not os.path.isdir(root):
            continue
        for pat in patterns:
            for match in sorted(glob.glob(os.path.join(root, pat)), reverse=True):
                if os.path.isfile(match):
                    found.append(match)
    return found


def _windows_registry_browsers() -> list[str]:
    """Read Chrome / Edge install paths from Windows App Paths registry keys."""
    if os.name != 'nt':
        return []
    try:
        import winreg
    except ImportError:
        return []
    found = []
    for exe in ('chrome.exe', 'msedge.exe', 'brave.exe'):
        subkey = rf'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}'
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, '')
                    if isinstance(val, str) and val.strip():
                        found.append(val.strip().strip('"'))
            except OSError:
                continue
    return found


def candidate_browsers() -> list[str]:
    """
    Return existing Chromium-based browser executables on this machine in preference order.
    On Windows, prefer Chrome over Edge when both are installed because Edge's Startup Boost
    and background helpers are more aggressive; Edge remains the built-in fallback.
    """
    system = platform.system()
    candidates = []
    if system == 'Windows':
        program_files = [
            os.environ.get('PROGRAMFILES', r'C:\Program Files'),
            os.environ.get('PROGRAMFILES(X86)', r'C:\Program Files (x86)'),
            os.environ.get('LOCALAPPDATA', ''),
        ]
        # Prefer Google Chrome -> Microsoft Edge -> Brave -> Chromium
        rel_paths = [
            r'Google\Chrome\Application\chrome.exe',
            r'Microsoft\Edge\Application\msedge.exe',
            r'BraveSoftware\Brave-Browser\Application\brave.exe',
            r'Chromium\Application\chrome.exe',
        ]
        for rel in rel_paths:
            for base in program_files:
                if base:
                    candidates.append(os.path.join(base, rel))
        candidates.extend(_windows_registry_browsers())
        for exe in ('chrome.exe', 'msedge.exe', 'chromium.exe'):
            found = shutil.which(exe)
            if found:
                candidates.append(found)
    elif system == 'Darwin':
        candidates.extend([
            '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
            '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
            '/Applications/Chromium.app/Contents/MacOS/Chromium',
            '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
        ])
    else:
        for exe in (
            'google-chrome',
            'google-chrome-stable',
            'chromium',
            'chromium-browser',
            'microsoft-edge',
            'microsoft-edge-stable',
            'brave-browser',
        ):
            found = shutil.which(exe)
            if found:
                candidates.append(found)
        candidates.extend([
            '/usr/bin/google-chrome',
            '/usr/bin/chromium',
            '/usr/bin/chromium-browser',
            '/snap/bin/chromium',
        ])

    candidates.extend(_playwright_chromium_candidates())

    seen = set()
    result = []
    for path in candidates:
        if not path:
            continue
        norm = os.path.normpath(path)
        key = norm.lower() if system == 'Windows' else norm
        if key in seen:
            continue
        if os.path.isfile(norm):
            seen.add(key)
            result.append(norm)
    return result


def resolve_browser_candidates(configured: str = 'auto') -> list[str]:
    """
    Resolve ordered browser executables to try.
    When `configured` is an explicit path, returns `[resolved_path]` (raising if missing).
    When `configured == 'auto'`, returns all detected candidates in preference order.
    """
    raw = (configured or '').strip().strip('"').strip("'")
    if raw and raw.lower() != 'auto':
        if os.path.isfile(raw):
            return [os.path.normpath(raw)]
        which = shutil.which(raw)
        if which:
            return [os.path.normpath(which)]
        logger.critical(f'Configured CloudGame.BrowserPath does not exist: {raw}')
        raise NeedPlayerError('no_browser', f'Browser executable not found: {raw}')

    found = candidate_browsers()
    if found:
        return found

    logger.critical(
        'No Chromium-based browser (Chrome / Edge / Chromium) found for Web Cloud Game. '
        'Install Chrome or Edge, or set CloudGame.BrowserPath to the browser executable.'
    )
    raise NeedPlayerError('no_browser', 'No Chromium-based browser found for Web Cloud Game')


def find_chromium(configured: str = 'auto') -> str:
    """
    Resolve the primary Chromium executable path from user config or auto-detection.

    Raises:
        RequestHumanTakeover: If no supported browser executable is found.
    """
    return resolve_browser_candidates(configured)[0]


def pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def _win_no_window_flags() -> int:
    if os.name != 'nt':
        return 0
    return getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)


def _find_profile_owner_pid_windows(profile_dir: str) -> int | None:
    """
    Query Chromium's own Windows ProcessSingleton message window (`Chrome_MessageWindow`
    whose window title equals the canonical `--user-data-dir` path).
    Returns the owning PID, or None if no browser holds `profile_dir`.
    """
    if os.name != 'nt':
        return None
    try:
        user32 = ctypes.windll.user32
        hwnd_message = ctypes.c_void_p(-3)  # HWND_MESSAGE
        user32.FindWindowExW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
        ]
        user32.FindWindowExW.restype = ctypes.c_void_p
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        user32.GetWindowThreadProcessId.restype = ctypes.c_ulong

        norm = os.path.normpath(os.path.abspath(profile_dir))
        variants = [norm]
        if norm.endswith('\\'):
            variants.append(norm.rstrip('\\'))
        for title in variants:
            hwnd = user32.FindWindowExW(hwnd_message, None, 'Chrome_MessageWindow', title)
            if hwnd:
                pid = ctypes.c_ulong(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value > 0:
                    return int(pid.value)
    except Exception:
        pass
    return None


def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == 'nt':
        try:
            kernel32 = ctypes.windll.kernel32
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                code = ctypes.c_ulong(0)
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return code.value == STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        # A zombie holds nothing any more, but answers to signal 0: in a container without an init process nobody
        # reaps the browser of a worker that died
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:
        return True


def _kill_pid_tree(pid: int) -> None:
    """Terminate a browser process and all its child processes cleanly."""
    if pid <= 0:
        return
    if os.name == 'nt':
        try:
            subprocess.run(
                ['taskkill', '/F', '/T', '/PID', str(pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=8.0,
                creationflags=_win_no_window_flags(),
            )
        except Exception as e:
            logger.warning(f'taskkill failed for PID {pid}: {e}')
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and _is_pid_alive(pid):
        time.sleep(0.1)
    if _is_pid_alive(pid):
        try:
            # Browsers of APC lead their own process group, see ChromiumProcess.start()
            if os.getpgid(pid) == pid:
                os.killpg(pid, signal.SIGKILL)
            else:
                os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and _is_pid_alive(pid):
            time.sleep(0.05)


def _find_profile_pids_by_cmdline_windows(profile_dir: str) -> list[int]:
    """
    Fallback Windows lookup when `Lockfile` is still held without a visible `Chrome_MessageWindow`:
    find ONLY browser PIDs whose CommandLine references this exact APC `profile_dir`.
    Never matches the user's personal Chrome / Edge processes.
    """
    if os.name != 'nt':
        return []
    norm = os.path.normpath(os.path.abspath(profile_dir))
    escaped = norm.replace("'", "''")
    ps_cmd = (
        f"$p = '{escaped}'; "
        "Get-CimInstance Win32_Process | "
        "Where-Object { $_.Name -in @('chrome.exe','msedge.exe','chromium.exe','brave.exe') "
        "-and $_.CommandLine -and $_.CommandLine.IndexOf($p, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 } | "
        "Select-Object -ExpandProperty ProcessId"
    )
    try:
        res = subprocess.run(
            ['powershell', '-NoProfile', '-NonInteractive', '-Command', ps_cmd],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=6.0,
            text=True,
            creationflags=_win_no_window_flags(),
        )
        pids = []
        for line in (res.stdout or '').splitlines():
            line = line.strip()
            if line.isdigit():
                pids.append(int(line))
        return pids
    except Exception:
        return []


def _read_devtools_active_port(profile_dir: str) -> tuple[int, str] | None:
    """Read `(port, ws_path)` from `<profile_dir>/DevToolsActivePort` if present and valid."""
    path = os.path.join(profile_dir, 'DevToolsActivePort')
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            lines = [line.strip() for line in f.read().splitlines() if line.strip()]
        if lines and lines[0].isdigit():
            port = int(lines[0])
            ws_path = lines[1] if len(lines) > 1 else ''
            if 1 <= port <= 65535:
                return port, ws_path
    except OSError:
        pass
    return None


def _try_cdp_browser_close(port: int, ws_path: str = '') -> bool:
    """Ask a running APC Chromium instance on `127.0.0.1:<port>` to close cleanly via CDP."""
    if not port:
        return False
    try:
        from module.device.cloud_cdp import CDPClient
        ws_url = ''
        if ws_path and ws_path.startswith('/'):
            ws_url = f'ws://127.0.0.1:{port}{ws_path}'
        else:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(f'http://127.0.0.1:{port}/json/version', timeout=1.0) as resp:
                info = json.loads(resp.read().decode('utf-8'))
            ws_url = info.get('webSocketDebuggerUrl', '')
        if not ws_url:
            return False
        cdp = CDPClient(ws_url, connect_timeout=1.5)
        try:
            cdp.call('Browser.close', timeout=2.0)
            return True
        finally:
            cdp.close()
    except Exception:
        return False


def _read_tracked_pid(profile_dir: str) -> int | None:
    path = os.path.join(profile_dir, BROWSER_PID_FILE)
    if not os.path.isfile(path):
        return None
    try:
        raw = open(path, encoding='utf-8').read().strip()
        if raw.isdigit():
            return int(raw)
    except OSError:
        pass
    return None


def _write_tracked_pid(profile_dir: str, pid: int | None) -> None:
    path = os.path.join(profile_dir, BROWSER_PID_FILE)
    try:
        if pid and pid > 0:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(str(int(pid)))
        elif os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _is_lockfile_held_windows(profile_dir: str) -> bool:
    """Return True if `<profile_dir>/Lockfile` exists and is locked by an active Windows process."""
    if os.name != 'nt':
        return False
    lock_path = os.path.join(profile_dir, 'Lockfile')
    if not os.path.exists(lock_path):
        return False
    try:
        os.remove(lock_path)
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _is_browser_of_profile(pid: int, profile_dir: str) -> bool:
    """
    Whether `pid` is a running Chromium main process with exactly this `--user-data-dir`. Pids are reused: the pid in a
    stale lock can belong to anything, the user's own browser included.
    """
    if not pid or not _is_pid_alive(pid):
        return False
    try:
        cmdline = psutil.Process(pid).cmdline()
    except psutil.Error:
        # Windows hides the command line of elevated processes; its message window still names the profile
        return _find_profile_owner_pid_windows(profile_dir) == pid
    if any(arg.startswith('--type=') for arg in cmdline):
        return False
    prefix = '--user-data-dir='
    return any(
        _same_path(arg[len(prefix):].strip('"'), profile_dir) for arg in cmdline if arg.startswith(prefix)
    )


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _read_singleton_lock_pid(profile_dir: str) -> int | None:
    """The pid in Chromium's own lock on POSIX, a symlink to `<hostname>-<pid>`"""
    try:
        pid = os.readlink(os.path.join(profile_dir, 'SingletonLock')).rsplit('-', 1)[-1]
    except (OSError, AttributeError):
        return None
    return int(pid) if pid.isdigit() else None


def _find_profile_browsers(profile_dir: str) -> list[int]:
    """Pids of the running Chromium main processes on this profile, whoever started them."""
    pids = {_read_tracked_pid(profile_dir), _read_owner_record(profile_dir).get('browser')}
    if os.name == 'nt':
        pids.add(_find_profile_owner_pid_windows(profile_dir))
    else:
        pids.add(_read_singleton_lock_pid(profile_dir))
    return sorted(pid for pid in pids if isinstance(pid, int) and _is_browser_of_profile(pid, profile_dir))


def _process_start(pid: int) -> float | None:
    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return None


def _is_same_process(pid, start) -> bool:
    """Whether `pid` is still the process that started at `start`, and no later one with the same number."""
    if not isinstance(pid, int) or not isinstance(start, (int, float)) or not _is_pid_alive(pid):
        return False
    now = _process_start(pid)
    return now is not None and abs(now - start) < 5


def _read_owner_record(profile_dir: str) -> dict:
    try:
        with open(os.path.join(profile_dir, BROWSER_OWNER_FILE), encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_owner_record(profile_dir: str, pid: int, role: str) -> None:
    """Remember which APC process runs the browser `pid`, for the next one that wants the profile."""
    data = {
        'browser': pid,
        'browser_start': _process_start(pid),
        'owner': os.getpid(),
        'owner_start': _process_start(os.getpid()),
        'role': role,
    }
    try:
        with open(os.path.join(profile_dir, BROWSER_OWNER_FILE), 'w', encoding='utf-8') as f:
            json.dump(data, f)
    except OSError:
        pass


def _forget_browser(profile_dir: str, pids) -> None:
    """Remove the notes about a browser that ended, unless another process has written its own meanwhile."""
    if _read_tracked_pid(profile_dir) in pids:
        _write_tracked_pid(profile_dir, None)
    if _read_owner_record(profile_dir).get('browser') in pids:
        try:
            os.remove(os.path.join(profile_dir, BROWSER_OWNER_FILE))
        except OSError:
            pass


def _browser_owner(profile_dir: str, pid: int) -> tuple[int, str] | None:
    """
    Returns:
        The living APC process that uses the browser `pid` and its role ('game' or 'login'), None if the browser was
        left behind.
    """
    record = _read_owner_record(profile_dir)
    if record.get('browser') == pid and _is_same_process(pid, record.get('browser_start')):
        if _is_same_process(record.get('owner'), record.get('owner_start')):
            return record['owner'], str(record.get('role') or 'game')
    # Started by a version without the record, or the clock was set meanwhile
    try:
        parent = psutil.Process(pid).parent()
        if parent is not None and parent.pid > 1 and 'python' in parent.name().lower():
            return parent.pid, str(record.get('role') or 'game') if record.get('browser') == pid else 'game'
    except psutil.Error:
        pass
    return None


def _assert_profile_free(profile_dir: str, pids) -> None:
    """
    Raises:
        BrowserInUseError: If another living APC process plays in one of the browsers. A login window may be taken
            over: the player started the scheduler with it still open.
    """
    for pid in pids:
        owner = _browser_owner(profile_dir, pid)
        if owner is None:
            continue
        owner_pid, role = owner
        if owner_pid != os.getpid() and role != 'login':
            raise BrowserInUseError(
                f'云游戏浏览器正被另一个正在运行的 APC 使用（APC 进程 {owner_pid}，浏览器进程 {pid}）。'
                f'请停止或关闭那个 APC，之后会自动重试，无需重启 / '
                f'The cloud game browser is in use by another running APC (APC process {owner_pid}, browser process '
                f'{pid}). Stop or close that APC, the start is tried again by itself'
            )


def is_profile_in_use(profile_dir: str) -> bool:
    """Whether another running APC plays in the browser of this profile. Launches and closes nothing."""
    try:
        _assert_profile_free(profile_dir, _find_profile_browsers(profile_dir))
    except BrowserInUseError:
        return True
    return False


def cleanup_profile_processes(profile_dir: str) -> None:
    """
    Ensure no lingering APC-owned Chromium process holds `profile_dir` before launching a new one.

    - Chromium allows one process per `--user-data-dir`: `SingletonLock` on POSIX (the second one exits with code 21),
      `Chrome_MessageWindow` + `Lockfile` on Windows (the second one hands over to the first and exits with code 0
      without opening the new CDP port).
    - The holder can be a GUI login browser, the browser of a worker that was killed, or an Edge Startup Boost
      background child: it is closed. It can also belong to another APC that is running: that one is left alone.
    - ONLY processes bound to THIS exact APC `profile_dir` are touched, never the user's personal Chrome / Edge windows.

    Raises:
        BrowserInUseError: If another living APC process plays in the browser of this profile
    """
    if not os.path.isdir(profile_dir):
        return
    pids = _find_profile_browsers(profile_dir)
    _assert_profile_free(profile_dir, pids)

    # 1. Close it over its DevTools port first, so cookies & Local Storage flush cleanly to disk.
    active = _read_devtools_active_port(profile_dir)
    if active is not None and (pids or os.name == 'nt'):
        old_port, old_ws_path = active
        if _tcp_port_open(old_port, timeout=0.25):
            logger.info(f'Closing previous APC Chromium holding profile on port {old_port}')
            _try_cdp_browser_close(old_port, old_ws_path)
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline and (
                    _tcp_port_open(old_port, timeout=0.15) or any(_is_pid_alive(pid) for pid in pids)):
                time.sleep(0.1)

    # 2. Terminate what is still there
    for pid in pids:
        if _is_pid_alive(pid):
            logger.info(f'Terminating stale APC Chromium tree (PID {pid}) holding {profile_dir}')
            _kill_pid_tree(pid)

    if os.name == 'nt':
        if pids:
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                if _find_profile_owner_pid_windows(profile_dir) is None and not _is_lockfile_held_windows(profile_dir):
                    break
                time.sleep(0.1)

        # 3. Fallback if Lockfile is still held by an orphan child without Chrome_MessageWindow
        if _is_lockfile_held_windows(profile_dir):
            extra_pids = _find_profile_pids_by_cmdline_windows(profile_dir)
            for pid in extra_pids:
                logger.info(f'Terminating orphan APC Chromium (PID {pid}) holding Lockfile in {profile_dir}')
                _kill_pid_tree(pid)
            if extra_pids:
                time.sleep(0.5)

    for name in ('Lockfile', 'DevToolsActivePort', BROWSER_PID_FILE, BROWSER_OWNER_FILE):
        p = os.path.join(profile_dir, name)
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError:
            pass
    _cleanup_stale_singleton_locks(profile_dir)


def _cleanup_stale_singleton_locks(profile_dir: str) -> None:
    """
    Remove Chromium's SingletonLock/Socket/Cookie symlinks on POSIX if no running browser of this profile holds them.
    A lock whose pid went to another program meanwhile, or that was written in another container, is stale too.
    """
    if os.name == 'nt' or not os.path.lexists(os.path.join(profile_dir, 'SingletonLock')):
        return
    pid = _read_singleton_lock_pid(profile_dir)
    if pid and _is_browser_of_profile(pid, profile_dir):
        return
    logger.info(f'Remove the stale browser lock of process {pid} in {profile_dir}')
    for name in ('SingletonLock', 'SingletonSocket', 'SingletonCookie'):
        p = os.path.join(profile_dir, name)
        try:
            if os.path.lexists(p):
                os.unlink(p)
        except OSError:
            pass


def _is_linux_root() -> bool:
    return hasattr(os, 'geteuid') and os.geteuid() == 0


def _in_container() -> bool:
    """Detect Docker / Podman / Kubernetes container runtime where Chromium userns sandbox is unavailable."""
    if os.environ.get('APC_CONTAINER') == '1':
        return True
    return os.path.exists('/.dockerenv') or os.path.exists('/run/.containerenv')


def _tcp_port_open(port: int, timeout: float = 0.3) -> bool:
    if not port:
        return False
    try:
        with socket.create_connection(('127.0.0.1', int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _clean_browser_env(headless: bool = False) -> dict[str, str]:
    """
    Build a clean environment for the spawned browser so Electron/Node env vars inherited from
    `AzurPromiliaCopilot.exe` never interfere with Chrome or Edge startup on Windows, and
    headless Linux Chromium stays inside its parent systemd service cgroup instead of escaping
    into `app-org.chromium.Chromium-*.scope` via the user session D-Bus.
    """
    child_env = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if ku in _STRIP_CHILD_ENV_EXACT or ku.startswith('ELECTRON_'):
            continue
        child_env[k] = v
    if headless and platform.system() == 'Linux':
        child_env['DBUS_SESSION_BUS_ADDRESS'] = 'disabled:'
    return child_env


def _read_stderr_tail(stderr_path: str, max_chars: int = 600) -> str:
    if not stderr_path or not os.path.isfile(stderr_path):
        return ''
    try:
        with open(stderr_path, encoding='utf-8', errors='replace') as f:
            text = f.read()
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if not lines:
            return ''
        joined = ' | '.join(lines[-6:])
        return joined[-max_chars:]
    except OSError:
        return ''


# Browsers started by this process and not stopped yet
_RUNNING_BROWSERS: list['ChromiumProcess'] = []
_EXIT_HOOKS = {'pid': 0}


def _install_exit_hooks() -> None:
    """
    No browser outlives the process that started it. atexit covers a normal end, an exception and Ctrl+C; a process
    ended by a signal (`kill`, `timeout`, a closed terminal, the GUI force-stopping a worker) skips atexit.
    Handlers set by others are left alone.
    """
    if _EXIT_HOOKS['pid'] != os.getpid():
        _EXIT_HOOKS['pid'] = os.getpid()
        atexit.register(_stop_browsers_at_exit)
    if threading.current_thread() is not threading.main_thread():
        return
    for name in ('SIGTERM', 'SIGHUP', 'SIGBREAK'):
        signum = getattr(signal, name, None)
        if signum is not None and signal.getsignal(signum) == signal.SIG_DFL:
            signal.signal(signum, _stop_browsers_on_signal)


def _stop_browsers_at_exit() -> None:
    if _EXIT_HOOKS['pid'] != os.getpid():
        return
    for browser in list(_RUNNING_BROWSERS):
        browser.stop()


def _stop_browsers_on_signal(signum, frame) -> None:
    """
    Runs between two instructions of the main thread, whatever locks it holds: no logging, no CDP. Chromium ends at once
    then, what it had not written to the profile in the last seconds is lost; stop() is the clean way.
    """
    if _EXIT_HOOKS['pid'] == os.getpid():
        for browser in list(_RUNNING_BROWSERS):
            browser.terminate()
    if os.name == 'nt':
        os._exit(128 + signum)
    # End the way it would have without this handler
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


class ChromiumProcess:
    """
    Lifecycle manager for a dedicated Chromium instance with persistent profile and local CDP port.
    """

    def __init__(
        self,
        browser_path: str,
        profile_dir: str,
        headless: bool = True,
        width: int = 1280,
        height: int = 720,
        app_url: str = 'about:blank',
        role: str = 'game',
    ):
        # 'game', or 'login' for a login window, which a starting game may take over
        self.role = role
        self.browser_path = os.path.normpath(browser_path)
        self.profile_dir = os.path.normpath(os.path.abspath(profile_dir))
        self.headless = headless
        self.width = width
        self.height = height
        self.app_url = app_url
        self.port = 0
        self.proc: subprocess.Popen | None = None
        self._owner_pid: int | None = None
        self._detached_handoff = False
        self._stderr_path = os.path.join(self.profile_dir, BROWSER_STDERR_FILE)
        self._stderr_file = None

    def is_alive(self) -> bool:
        if self.proc is not None and self.proc.poll() is None:
            return True
        if self._detached_handoff:
            if self._owner_pid and _is_pid_alive(self._owner_pid):
                return True
            if self.port and _tcp_port_open(self.port, timeout=0.25):
                return True
        return False

    def _build_args(self) -> list[str]:
        # Visible windows include OS title bar + Chrome toolbar (~100px); keep window generous so
        # Emulation.setDeviceMetricsOverride can still render 1280x720 cleanly without clipping.
        win_w = self.width if self.headless else max(self.width, 1300)
        win_h = self.height if self.headless else max(self.height + 110, 840)

        args = [
            self.browser_path,
            f'--remote-debugging-port={self.port}',
            '--remote-allow-origins=*',
            f'--user-data-dir={self.profile_dir}',
            f'--window-size={win_w},{win_h}',
            '--lang=zh-CN',
            '--no-first-run',
            '--no-default-browser-check',
            '--disable-background-mode',
            '--disable-background-networking',
            '--disable-background-timer-throttling',
            '--disable-backgrounding-occluded-windows',
            '--disable-renderer-backgrounding',
            '--disable-extensions',
            '--disable-component-extensions-with-background-pages',
            '--disable-default-apps',
            '--disable-sync',
            '--no-service-autorun',
            '--disable-popup-blocking',
            '--disable-prompt-on-repost',
            '--metrics-recording-only',
            '--disable-blink-features=AutomationControlled',
            '--disable-features=msEdgeStartupBoost,Translate,OptimizationHints,MediaRouter,CalculateNativeWinOcclusion',
            '--autoplay-policy=no-user-gesture-required',
            '--mute-audio',
        ]
        if self.headless:
            args.extend([
                '--headless=new',
                '--disable-audio-output',
                '--disable-breakpad',
                '--disable-crash-reporter',
                '--renderer-process-limit=2',
                '--num-raster-threads=2',
                '--js-flags=--max-old-space-size=768',
            ])
            if platform.system() == 'Linux':
                args.extend([
                    '--use-gl=angle',
                    '--use-angle=swiftshader',
                    '--enable-unsafe-swiftshader',
                ])
            else:
                # On Windows / macOS, headless hardware video decoders (D3D11VA / MediaFoundation /
                # VideoToolbox) can stall at 0x0 or 2x2 black frames without a visible swapchain.
                # Force Chromium's built-in software H.264 decoder for deterministic 720p WebRTC frames.
                args.append('--disable-accelerated-video-decode')
        if _is_linux_root() or _in_container():
            args.append('--no-sandbox')
            args.append('--disable-dev-shm-usage')

        args.append(self.app_url)
        return args

    def start(self, timeout: float = 20.0) -> str:
        """
        Launch Chromium and return the page target WebSocket debugger URL.
        """
        if self.is_alive():
            return self.wait_page_ws_url(timeout=5.0)

        os.makedirs(self.profile_dir, exist_ok=True)
        cleanup_profile_processes(self.profile_dir)
        try:
            return self._launch(timeout)
        except RuntimeError as e:
            if not self._is_profile_lock_error(e):
                raise
            # Another browser got hold of the profile since the cleanup, or was still about to end
            logger.warning('The browser profile is locked, clean up and launch again')
            cleanup_profile_processes(self.profile_dir)
            return self._launch(timeout)

    @staticmethod
    def _is_profile_lock_error(error: Exception) -> bool:
        text = str(error)
        if os.name == 'nt' and '(code=0)' in text:
            # Handed over to the browser that holds the profile
            return True
        return any(word in text for word in ('(code=21)', 'process_singleton', 'ProcessSingleton', 'SingletonLock'))

    def _launch(self, timeout: float) -> str:
        self.port = pick_free_port()
        self._owner_pid = None
        self._detached_handoff = False

        args = self._build_args()
        logger.info(
            f'Launch Chromium (headless={self.headless}, port={self.port}, profile={self.profile_dir}): '
            f'{self.browser_path}'
        )

        self._close_stderr_file()
        try:
            self._stderr_file = open(self._stderr_path, 'wb')
            stderr_target = self._stderr_file
        except OSError:
            self._stderr_file = None
            stderr_target = subprocess.DEVNULL

        popen_kwargs: dict = {
            'stdin': subprocess.DEVNULL,
            'stdout': subprocess.DEVNULL,
            'stderr': stderr_target,
            'env': _clean_browser_env(headless=self.headless),
        }
        if os.name == 'nt':
            # Avoid flashing a console window for headless runs while keeping normal GUI launch clean
            popen_kwargs['creationflags'] = _win_no_window_flags() if self.headless else 0
        else:
            popen_kwargs['start_new_session'] = True

        self.proc = subprocess.Popen(args, **popen_kwargs)
        if self.headless and hasattr(os, 'setpriority') and hasattr(os, 'PRIO_PROCESS'):
            try:
                os.setpriority(os.PRIO_PROCESS, self.proc.pid, 5)
            except OSError:
                pass
        if self not in _RUNNING_BROWSERS:
            _RUNNING_BROWSERS.append(self)
        _install_exit_hooks()
        _write_tracked_pid(self.profile_dir, self.proc.pid)
        _write_owner_record(self.profile_dir, self.proc.pid, self.role)

        try:
            ws_url = self.wait_page_ws_url(timeout=timeout)
            owner = _find_profile_owner_pid_windows(self.profile_dir) if os.name == 'nt' else None
            if owner:
                self._owner_pid = owner
                _write_tracked_pid(self.profile_dir, owner)
                _write_owner_record(self.profile_dir, owner, self.role)
            return ws_url
        except Exception:
            tail = _read_stderr_tail(self._stderr_path)
            if tail:
                logger.error(f'Chromium stderr tail: {tail}')
            self.stop()
            raise

    def _query_page_ws_url(self, opener, port: int) -> tuple[str | None, Exception | None]:
        """Try one non-blocking poll against `127.0.0.1:<port>/json/list`."""
        # Fast TCP reachability probe avoids Windows' 2-second SYN-retry stall per closed-port poll
        if not _tcp_port_open(port, timeout=0.35):
            return None, OSError(f'port {port} not listening yet')
        list_url = f'http://127.0.0.1:{port}/json/list'
        try:
            with opener.open(list_url, timeout=1.5) as resp:
                targets = json.loads(resp.read().decode('utf-8'))
            for target in targets:
                if target.get('type') == 'page' and target.get('webSocketDebuggerUrl'):
                    return target['webSocketDebuggerUrl'], None
            # Create a blank page target if none exists yet
            new_url = f'http://127.0.0.1:{port}/json/new?about:blank'
            req = urllib.request.Request(new_url, method='PUT')
            try:
                with opener.open(req, timeout=1.5) as resp:
                    created = json.loads(resp.read().decode('utf-8'))
                if created.get('webSocketDebuggerUrl'):
                    return created['webSocketDebuggerUrl'], None
            except Exception:
                pass
            return None, None
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as e:
            return None, e

    def wait_page_ws_url(self, timeout: float = 20.0) -> str:
        """
        Poll `http://127.0.0.1:<port>/json` until a `page` target exposes `webSocketDebuggerUrl`.

        On Windows, Chrome / Edge can occasionally exit the initial launcher process with `code=0`
        while a de-elevated or relaunched child browser actually opens the requested debug port.
        When `code == 0`, allow a brief handoff grace window (`4.0s`) to detect the real browser
        port before raising a startup error.
        """
        deadline = time.monotonic() + timeout
        last_err = None
        handoff_deadline: float | None = None
        # Never route localhost CDP traffic through system HTTP proxies
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        while time.monotonic() < deadline:
            # Check both the requested port and DevToolsActivePort (if Chromium wrote it)
            poll_port = self.port
            active = _read_devtools_active_port(self.profile_dir)
            if active is not None and active[0] != poll_port and _tcp_port_open(active[0], timeout=0.2):
                poll_port = active[0]
                self.port = poll_port

            ws_url, err = self._query_page_ws_url(opener, poll_port)
            if ws_url:
                if self.proc is not None and self.proc.poll() is not None:
                    self._detached_handoff = True
                    self._owner_pid = _find_profile_owner_pid_windows(self.profile_dir)
                    logger.info(
                        f'Chromium launcher exited (code={self.proc.returncode}) after handing off '
                        f'to browser on port {self.port} (owner_pid={self._owner_pid})'
                    )
                return ws_url
            if err is not None:
                last_err = err

            if self.proc is not None and self.proc.poll() is not None:
                code = self.proc.returncode
                # On Windows, exit code 0 can mean launcher handoff (e.g. de-elevation from Admin):
                # wait up to 4.0s for the child browser to bind the CDP port before failing.
                if os.name == 'nt' and code == 0:
                    if handoff_deadline is None:
                        handoff_deadline = min(deadline, time.monotonic() + 4.0)
                    if time.monotonic() < handoff_deadline:
                        time.sleep(0.2)
                        continue
                tail = _read_stderr_tail(self._stderr_path)
                detail = f'; stderr: {tail}' if tail else ''
                raise RuntimeError(f'Chromium exited unexpectedly during startup (code={code}){detail}')

            time.sleep(0.15)

        tail = _read_stderr_tail(self._stderr_path)
        detail = f'; stderr: {tail}' if tail else ''
        raise TimeoutError(f'Timed out waiting for Chromium CDP on port {self.port}: {last_err}{detail}')

    def _close_stderr_file(self) -> None:
        f = self._stderr_file
        self._stderr_file = None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass

    def terminate(self, timeout: float = 3.0) -> None:
        """End the browser at once, for a process that is being ended itself."""
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        if os.name == 'nt':
            _kill_pid_tree(self._owner_pid or proc.pid)
            return
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()

    def stop(self, graceful_cdp: bool = True) -> None:
        if self in _RUNNING_BROWSERS:
            _RUNNING_BROWSERS.remove(self)
        proc = self.proc
        port = self.port
        owner_pid = self._owner_pid
        self.proc = None
        self._owner_pid = None
        self._detached_handoff = False

        # 1. Request graceful Chromium shutdown over CDP first so cookies & Local Storage flush cleanly
        if graceful_cdp and port and _tcp_port_open(port, timeout=0.25):
            active = _read_devtools_active_port(self.profile_dir)
            ws_path = active[1] if (active and active[0] == port) else ''
            if _try_cdp_browser_close(port, ws_path):
                wait_end = time.monotonic() + 2.5
                while time.monotonic() < wait_end:
                    proc_done = proc is None or proc.poll() is not None
                    owner_done = owner_pid is None or not _is_pid_alive(owner_pid)
                    if proc_done and owner_done:
                        break
                    time.sleep(0.1)

        # 2. Terminate remaining process tree cleanly
        try:
            if proc is not None and proc.poll() is None:
                if os.name == 'nt':
                    _kill_pid_tree(proc.pid)
                    try:
                        proc.wait(timeout=3.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2.0)
                else:
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                    except OSError:
                        proc.terminate()
                    try:
                        proc.wait(timeout=4.0)
                    except subprocess.TimeoutExpired:
                        try:
                            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                        except OSError:
                            proc.kill()
                        proc.wait(timeout=2.0)

            if os.name == 'nt':
                # Also ensure any detached/handoff owner PID holding this profile dir is stopped
                remaining = set()
                if owner_pid and _is_pid_alive(owner_pid):
                    remaining.add(owner_pid)
                win_owner = _find_profile_owner_pid_windows(self.profile_dir)
                if win_owner:
                    holder = _browser_owner(self.profile_dir, win_owner)
                    if holder is None or holder[0] == os.getpid():
                        remaining.add(win_owner)
                for pid in remaining:
                    _kill_pid_tree(pid)
        except Exception as e:
            logger.warning(f'Failed to stop Chromium process: {e}')
        finally:
            self._close_stderr_file()
            _forget_browser(self.profile_dir, {pid for pid in (proc and proc.pid, owner_pid) if pid})
