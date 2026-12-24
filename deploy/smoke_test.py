"""
Smoke test an assembled APC package, from the archive or from an unpacked folder.

    python deploy/smoke_test.py dist/AzurPromiliaCopilot-0.3.0-linux-x64.tar.gz [--port 22470]
    python deploy/smoke_test.py /path/to/AzurPromiliaCopilot --in-place

An archive is extracted into a temporary folder first, so the package itself never gets
config/*.db or log/ files. Update.AutoUpdate is turned off in the copy under test: with the
update channel online, the first start would otherwise replace the package with the release
the channel serves. Checks:
    1. the bundled python is the one inside toolkit/, and imports module.main of the package
    2. resources/app.asar of the shell == alasio/deploy_data/webapp/app.asar of the wheel
    3. optional (--electron): the shell starts the backend through the bundled python (found by
       walking up from the exe, cwd elsewhere), the window gets to the app page and loads the web UI
       in it, /api stays closed without the shell token, and the backend stops when the shell is killed
    4. headless backend: `<toolkit python> gui.py --port P` answers 200 on / (static frontend),
       401 on /api without a login; then with a Backend.Password set, POST /api/auth/login
       returns the session cookie and an authenticated /api request passes the gate
Runs on any python >= 3.8, stdlib only.
"""
import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

PRODUCT = 'AzurPromiliaCopilot'
PASSWORD = 'smoke-test-password'


def log(msg):
    print(f'[smoke] {msg}', flush=True)


def fail(msg):
    print(f'[smoke] FAIL: {msg}', flush=True)
    raise SystemExit(1)


def sha256(path):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def extract(archive, dst):
    log(f'extracting {archive}')
    if archive.endswith('.zip'):
        # keep the unix modes / symlinks written by assemble.py
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                path = os.path.join(dst, *info.filename.rstrip('/').split('/'))
                mode = info.external_attr >> 16
                if info.is_dir():
                    os.makedirs(path, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(path), exist_ok=True)
                if (mode & 0o170000) == 0o120000 and os.name != 'nt':
                    os.symlink(z.read(info).decode('utf-8'), path)
                    continue
                with z.open(info) as src, open(path, 'wb') as f:
                    shutil.copyfileobj(src, f)
                if mode & 0o111 and os.name != 'nt':
                    os.chmod(path, 0o755)
    else:
        with tarfile.open(archive) as tar:
            if sys.version_info >= (3, 12):
                tar.extractall(dst, filter='tar')
            else:
                tar.extractall(dst)
    root = os.path.join(dst, PRODUCT)
    if not os.path.isdir(root):
        fail(f'{PRODUCT}/ not found in the archive')
    return root


def find_python(root):
    for rel in ('toolkit/python.exe', 'toolkit/bin/python3'):
        path = os.path.join(root, *rel.split('/'))
        if os.path.isfile(path):
            return path
    fail('no python in toolkit/')


def check_python(root, python):
    code = ('import json, sys, alasio, module.main;'
            'from module.config._index.mod_entry import MOD_ENTRY;'
            'mirrors = MOD_ENTRY.mirrors;'
            'print(json.dumps({"exe": sys.executable, "prefix": sys.prefix, "alasio": alasio.__file__,'
            '"main": module.main.__file__, "version": sys.version,'
            '"mirrors": mirrors.urls if mirrors else {}}))')
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON') and k != 'VIRTUAL_ENV'}
    r = subprocess.run([python, '-s', '-c', code], cwd=root, env=env, capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        fail(f'bundled python failed to import module.main:\n{r.stdout}\n{r.stderr}')
    info = json.loads(r.stdout.strip().splitlines()[-1])
    toolkit = os.path.realpath(os.path.join(root, 'toolkit'))
    for key in ('prefix', 'alasio', 'main'):
        path = os.path.realpath(info[key])
        base = toolkit if key != 'main' else os.path.realpath(root)
        if os.path.commonpath([path, base]) != base:
            fail(f'{key} resolved outside the package: {path}')
    log(f'python OK: {info["version"].split()[0]} at {info["exe"]}, module.main from the package')
    ledger = os.path.isfile(os.path.join(root, '.pack', 'index.pack'))
    log(f'update source: {info["mirrors"] or "none"}, update ledger: {"yes" if ledger else "no"}')
    return info


def check_asar(root):
    candidates = [os.path.join(root, 'resources', 'app.asar'),
                  os.path.join(root, f'{PRODUCT}.app', 'Contents', 'Resources', 'app.asar')]
    shell = next((p for p in candidates if os.path.isfile(p)), None)
    if shell is None:
        log('no electron shell in the package, skipping the app.asar check')
        return
    wheel_asar = None
    for dirpath, _, files in os.walk(os.path.join(root, 'toolkit')):
        if dirpath.replace('\\', '/').endswith('alasio/deploy_data/webapp') and 'app.asar' in files:
            wheel_asar = os.path.join(dirpath, 'app.asar')
            break
    if wheel_asar is None:
        fail('alasio/deploy_data/webapp/app.asar is missing from the bundled alasio')
    if sha256(shell) != sha256(wheel_asar):
        fail('the shell app.asar differs from the wheel one, the shell self-update would revert it')
    with open(shell, 'rb') as f:
        if PRODUCT.encode() not in f.read():
            fail('the shell app.asar is not branded')
    log(f'app.asar OK: shell == wheel ({sha256(shell)[:12]}), branded')


def request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        r = conn.getresponse()
        return r.status, dict(r.getheaders()), r.read()
    finally:
        conn.close()


def set_password(root, password):
    path = os.path.join(root, 'config', 'deploy.yaml')
    with open(path, encoding='utf-8') as f:
        text = f.read()
    text, n = re.subn(r'(?m)^(  Password:).*$', rf'\1 {password}', text)
    if n != 1:
        fail('Backend.Password not found in config/deploy.yaml')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


class Backend:
    def __init__(self, root, python, port):
        self.root, self.python, self.port = root, python, port
        self.proc = None

    def __enter__(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON') and k != 'VIRTUAL_ENV'}
        log(f'starting {self.python} gui.py --port {self.port}')
        kwargs = {}
        if os.name == 'nt':
            kwargs['creationflags'] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs['start_new_session'] = True
        self.out = open(os.path.join(self.root, f'smoke-backend-{self.port}.log'), 'wb')
        # stdin is a pipe: closing it tells the supervisor its host is gone -> graceful shutdown
        self.proc = subprocess.Popen([self.python, '-s', 'gui.py', '--host', '127.0.0.1', '--port', str(self.port)],
                                     cwd=self.root, env=env, stdin=subprocess.PIPE, stdout=self.out,
                                     stderr=subprocess.STDOUT, **kwargs)
        return self

    def wait_ready(self, timeout=180):
        start = time.time()
        while time.time() - start < timeout:
            if self.proc.poll() is not None:
                self.dump()
                fail(f'backend exited with {self.proc.returncode}')
            try:
                status, _, body = request(self.port, 'GET', '/')
                if status == 200:
                    log(f'GET / -> 200 ({len(body)} bytes) after {time.time() - start:.1f}s')
                    return body
            except OSError:
                pass
            time.sleep(1)
        self.dump()
        fail(f'backend did not answer on port {self.port} within {timeout}s')

    def dump(self):
        self.out.flush()
        with open(self.out.name, 'rb') as f:
            print(f.read().decode('utf-8', 'replace')[-6000:])

    def __exit__(self, *exc):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(20)
                log(f'backend stopped gracefully (exit {self.proc.returncode})')
            except subprocess.TimeoutExpired:
                log('backend did not stop in 20s, killing the tree')
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/T', '/F', '/PID', str(self.proc.pid)], capture_output=True)
                else:
                    import signal
                    os.killpg(self.proc.pid, signal.SIGKILL)
                self.proc.wait(10)
        self.out.close()


def check_backend(root, python, port):
    with Backend(root, python, port) as b:
        body = b.wait_ready()
        if b'<title>AzurPromiliaCopilot</title>' not in body:
            fail('GET / did not serve the branded frontend')
        status, _, body = request(port, 'GET', '/api/auth/renew')
        log(f'GET /api/auth/renew without password set -> {status} {body[:80]!r}')
        if status not in (401, 403):
            fail('the /api gate let an anonymous request through')
    # password login
    set_password(root, PASSWORD)
    with Backend(root, python, port) as b:
        b.wait_ready()
        status, headers, body = request(port, 'POST', '/api/auth/login', body=json.dumps({'pwd': 'wrong-password'}),
                                     headers={'Content-Type': 'application/json'})
        log(f'login with a wrong password -> {status}')
        if status == 200:
            fail('a wrong password was accepted')
        status, headers, body = request(port, 'POST', '/api/auth/login', body=json.dumps({'pwd': PASSWORD}),
                                     headers={'Content-Type': 'application/json'})
        cookie = headers.get('Set-Cookie') or headers.get('set-cookie') or ''
        log(f'login with the password -> {status}, cookie={"alasio_token=" in cookie}')
        if status != 200 or 'alasio_token=' not in cookie:
            fail(f'login failed: {status} {body[:200]!r}')
        token = cookie.split(';', 1)[0]
        status, _, body = request(port, 'GET', '/api/auth/renew', headers={'Cookie': token})
        log(f'GET /api/auth/renew with the cookie -> {status}')
        if status != 200:
            fail(f'authenticated request rejected: {status} {body[:200]!r}')
    if not os.path.isfile(os.path.join(root, 'config', 'apc.db')):
        fail('the backend did not create the default "apc" config (config/apc.db)')
    log('default config config/apc.db created')


def electron_exe(root):
    for rel in (f'{PRODUCT}.exe', PRODUCT, f'{PRODUCT}.app/Contents/MacOS/{PRODUCT}'):
        path = os.path.join(root, *rel.split('/'))
        if os.path.isfile(path):
            return path
    fail('electron executable not found in the package')


def set_port(root, port):
    path = os.path.join(root, 'config', 'deploy.yaml')
    with open(path, encoding='utf-8') as f:
        text = f.read()
    text, n = re.subn(r'(?m)^(  Port:).*$', rf'\1 {port}', text)
    if n != 1:
        fail('Backend.Port not found in config/deploy.yaml')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def set_auto_update(root, enabled):
    path = os.path.join(root, 'config', 'deploy.yaml')
    with open(path, encoding='utf-8') as f:
        text = f.read()
    text, n = re.subn(r'(?m)^(  AutoUpdate:).*$', rf'\1 {"true" if enabled else "false"}', text)
    if n != 1:
        fail('Update.AutoUpdate not found in config/deploy.yaml')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def port_alive(port):
    try:
        return request(port, 'GET', '/')[0] == 200
    except OSError:
        return False


def check_window(devtools, port, timeout=60):
    """
    A running backend says nothing about the window: up to 0.4.18 the one on macOS stayed on its
    blank root page (deploy/patches/0029). The devtools list of the shell tells where it is.
    """
    start = time.time()
    seen = []
    while time.time() - start < timeout:
        try:
            targets = json.loads(request(devtools, 'GET', '/json/list')[2])
        except (OSError, ValueError):
            targets = []
        seen = [f'{t.get("type")} {t.get("url")}' for t in targets]
        if any(t.get('type') == 'page' and t.get('url') == 'app://bundle/app' for t in targets) and \
                any(t.get('type') == 'iframe' and t.get('url', '').startswith(f'http://127.0.0.1:{port}/')
                    for t in targets):
            log(f'the window shows the web UI after {time.time() - start:.1f}s: {seen}')
            return
        time.sleep(1)
    fail(f'the window did not get to the web UI within {timeout}s, it is at {seen}')


def check_electron(root, port, timeout=150):
    """
    Start the electron shell (needs a display: xvfb-run on linux CI), wait until it brought up
    the backend through the bundled python, then hard-kill the shell and expect the backend to
    follow it (no orphan holding the port).
    """
    exe = electron_exe(root)
    set_port(root, port)
    devtools = port + 100
    args = [exe, f'--remote-debugging-port={devtools}']
    if sys.platform.startswith('linux'):
        args.append('--no-sandbox')
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON') and k != 'VIRTUAL_ENV'}
    # cwd outside the package: the shell must find the project by walking up from its exe
    cwd = tempfile.mkdtemp(prefix='apc-cwd-')
    out = open(os.path.join(cwd, 'electron.log'), 'wb')
    log(f'starting electron {exe} (backend port {port})')
    proc = subprocess.Popen(args, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT)
    try:
        start = time.time()
        while time.time() - start < timeout:
            if proc.poll() is not None:
                break
            if port_alive(port):
                break
            time.sleep(1)
        if not port_alive(port):
            out.flush()
            with open(out.name, 'rb') as f:
                print(f.read().decode('utf-8', 'replace')[-4000:])
            fail(f'electron did not bring the backend up on port {port} (electron exit={proc.poll()})')
        log(f'electron started the backend, GET / -> 200 after {time.time() - start:.1f}s')
        check_window(devtools, port)
        log_dir = os.path.join(root, 'log')
        gui_logs = [os.path.join(log_dir, f) for f in os.listdir(log_dir) if f.endswith('_gui.txt')]
        text = ''
        for path in gui_logs:
            with open(path, encoding='utf-8', errors='replace') as f:
                text += f.read()
        if '[ELECTRON_PID]' not in text or '[Shell] Install context' not in text:
            fail('the backend log has no electron host context')
        status, _, body = request(port, 'GET', '/api/auth/renew')
        if status not in (401, 403):
            fail(f'/api answered {status} to a request without the electron token')
        log(f'backend runs in electron mode, /api without token -> {status} (auth kept)')
    finally:
        if proc.poll() is None:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/F', '/PID', str(proc.pid)], capture_output=True)
            else:
                proc.kill()
            proc.wait(10)
        out.close()
    start = time.time()
    while time.time() - start < 40:
        if not port_alive(port):
            log(f'backend stopped {time.time() - start:.1f}s after the shell was killed')
            return
        time.sleep(1)
    fail('the backend kept running after the electron shell was killed (orphan backend)')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('package', help='archive (.zip / .tar.gz) or unpacked package folder')
    parser.add_argument('--port', type=int, default=22470)
    parser.add_argument('--in-place', action='store_true', help='test an unpacked folder in place (writes config/)')
    parser.add_argument('--keep', action='store_true', help='keep the temporary extraction')
    parser.add_argument('--electron', action='store_true',
                        help='also launch the electron shell (needs a display, e.g. xvfb-run on linux)')
    args = parser.parse_args()

    tmp = None
    if os.path.isdir(args.package):
        if not args.in_place:
            parser.error('pass --in-place to test a folder (the test writes config/ and log/ into it)')
        root = os.path.abspath(args.package)
    else:
        tmp = tempfile.mkdtemp(prefix='apc-smoke-')
        root = extract(os.path.abspath(args.package), tmp)
    try:
        python = find_python(root)
        set_auto_update(root, False)
        check_python(root, python)
        check_asar(root)
        if args.electron:
            check_electron(root, args.port + 1)
        check_backend(root, python, args.port)
        log('ALL OK')
    finally:
        if tmp and not args.keep:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    main()
