"""
Assemble the self-contained APC desktop package for one platform.

    python deploy/assemble.py --platform linux --arch arm64 --out /tmp/dist \\
        --wheelhouse deploy/.build/wheelhouse

Layout of the package (the "easy installer" folder of the Alasio runtime reference,
the project root is the mod root, a "self mod"):

    AzurPromiliaCopilot/
      AzurPromiliaCopilot[.exe] + electron runtime   win / linux: unpacked electron dir in the root
      AzurPromiliaCopilot.app/                       mac: the .app inside the project folder
      resources/app.asar                             = alasio/deploy_data/webapp/app.asar of the wheel
      toolkit/                                       python-build-standalone CPython + every dependency
      gui.py, module/, tasks/, assets/, bin/MaaTouch the mod tree at --ref (git-tracked files only)
      .pack/                                         update ledger, with --release-tree
      config/deploy.yaml                             prefilled: bundled python, 127.0.0.1:22467
      VERSION, BUILD-INFO.json

The electron exe has to sit inside the project root: the shell walks up from its own folder
until it finds config/deploy.yaml (an AppImage can not do that, so linux ships the dir).

With --release-tree (the export of deploy/build_packs.py for the same commit) the mod tree is
the one of the update channel and carries its ledger: the package starts as an install of that
release, the updater shows its version, and the first update applies the update pack instead
of checking every file. The files of the mod tree are shipped as they are: the updater
validates them against the channel and would revert a file the package changed.

Steps need: git, uv, node + npm (deploy/shell is installed with `npm ci` on first use).
The python dependencies are installed with `uv pip install --target --python-platform`, so a
package for another OS/arch can be assembled too; the electron shell is packaged by
electron-builder, which can only brand a windows exe on windows (or with wine) and a mac
app on macOS, so CI assembles each platform on its own runner.
"""
import argparse
import hashlib
import io
import json
import os
import platform as _platform
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
PRODUCT = 'AzurPromiliaCopilot'
APP_ID = 'com.xzerol.apc'
ELECTRON_VERSIONS = {'win': '45.8.2', 'linux': '22.3.27', 'mac': '22.3.27'}
BACKEND_HOST = '127.0.0.1'
BACKEND_PORT = 22467

# python-build-standalone, pinned
PBS_RELEASE = '20261124'
PBS_PYTHON = '3.13.18'
PBS_BASE = os.environ.get(
    'PBS_MIRROR', f'https://github.com/astral-sh/python-build-standalone/releases/download/{PBS_RELEASE}')

TARGETS = {
    # (platform, arch): (pbs triple, uv --python-platform, macos deployment target)
    ('win', 'x64'): ('x86_64-pc-windows-msvc', 'x86_64-pc-windows-msvc', None),
    ('linux', 'x64'): ('x86_64-unknown-linux-gnu', 'x86_64-manylinux_2_28', None),
    ('linux', 'arm64'): ('aarch64-unknown-linux-gnu', 'aarch64-manylinux_2_28', None),
    ('mac', 'arm64'): ('aarch64-apple-darwin', 'aarch64-apple-darwin', '13.0'),
    ('mac', 'x64'): ('x86_64-apple-darwin', 'x86_64-apple-darwin', '14.0'),
}

# Mod tree: tracked files that are development-only are not shipped (nor packed for the updater,
# deploy/build_packs.py). A change here changes the version of every release on the update channel
EXCLUDE_PREFIXES = ('.github/', 'deploy/', 'tests/', 'collection/', 'dev_tools/', 'docs/media/', 'docs/images/')
# Shipped although deploy/ is not: how a running APC knows its version (module/pause.py apc_version)
VERSION_FILE = 'deploy/VERSION'
EXCLUDE_FILES = {'.gitignore', 'requirements.in', 'requirements-dev.in', 'requirements-dev.txt', 'pyproject.toml'}

# electron-builder: locale packs of the GUI languages, same list as upstream electron-builder.yml
ELECTRON_LANGUAGES = ['en-US', 'zh-CN', 'zh_CN', 'zh-TW', 'zh_TW', 'ja-JP', 'es-ES']


def log(msg):
    print(f'[assemble] {msg}', flush=True)


def run(cmd, cwd=None, env=None):
    log(f'+ {" ".join(str(c) for c in cmd)}')
    subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, check=True)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def download(url, dst):
    if os.path.isfile(dst):
        return dst
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    log(f'download {url}')
    tmp = dst + '.part'
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'apc-assemble'})
            with urllib.request.urlopen(req, timeout=60) as r, open(tmp, 'wb') as f:
                shutil.copyfileobj(r, f, 1 << 20)
            os.replace(tmp, dst)
            return dst
        except OSError as e:
            log(f'download failed ({e}), retry {attempt + 1}')
            time.sleep(3 * (attempt + 1))
    raise SystemExit(f'Failed to download {url}')


def host_target():
    system = {'Windows': 'win', 'Linux': 'linux', 'Darwin': 'mac'}.get(_platform.system())
    machine = _platform.machine().lower()
    arch = {'x86_64': 'x64', 'amd64': 'x64', 'aarch64': 'arm64', 'arm64': 'arm64'}.get(machine)
    return system, arch


def read_version():
    with open(os.path.join(HERE, 'VERSION'), encoding='utf-8') as f:
        return f.read().strip()


# ---------------------------------------------------------------------------
# mod tree
# ---------------------------------------------------------------------------

def shipped(path):
    """
    Whether a git-tracked file (a '/'-separated path) is part of the mod tree a package ships.
    """
    if path == VERSION_FILE:
        return True
    if path.startswith(EXCLUDE_PREFIXES) or path in EXCLUDE_FILES:
        return False
    # private full screenshots of a real account are never shipped (gitignored anyway)
    return not (path.startswith('assets/') and path.rsplit('/', 1)[-1].startswith('~'))


def check_mod_tree(stage, source):
    for required in ('gui.py', 'module/main.py', 'config/deploy.template.yaml', 'bin/MaaTouch/maatouch',
                     'requirements.txt', 'module/config/_index/mod_entry.yaml', VERSION_FILE):
        if not os.path.isfile(os.path.join(stage, required)):
            raise SystemExit(f'{required} is not in {source}')


def export_mod(stage, ref):
    """
    Export git-tracked files at `ref` (git archive), minus the development-only parts.
    """
    data = subprocess.run(['git', 'archive', '--format=tar', ref], cwd=REPO_ROOT, check=True,
                          capture_output=True).stdout
    count = 0
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for m in tar.getmembers():
            name = m.name
            if m.isdir() or not shipped(name):
                continue
            dst = os.path.join(stage, *name.split('/'))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if m.issym():
                os.symlink(m.linkname, dst)
            else:
                with tar.extractfile(m) as src, open(dst, 'wb') as f:
                    shutil.copyfileobj(src, f)
                if m.mode & 0o111:
                    os.chmod(dst, 0o755)
            count += 1
    commit = subprocess.run(['git', 'rev-parse', f'{ref}^{{commit}}'], cwd=REPO_ROOT, check=True,
                            capture_output=True, text=True).stdout.strip()
    log(f'mod tree: {count} files from {ref} ({commit[:10]})')
    check_mod_tree(stage, ref)
    return commit


def unpack_release_tree(archive, work):
    """
    Extract the release tree of deploy/build_packs.py: repo/ (the mod tree with its .pack
    ledger), dep/ (alasio and msgspecerror as the update channel installs them, with their
    ledgers) and channel.json (version, release tag, source commit).

    Returns:
        tuple[str, dict]: folder it was extracted to, content of channel.json
    """
    folder = os.path.join(work, 'release-tree')
    with tarfile.open(archive) as tar:
        if sys.version_info >= (3, 12):
            tar.extractall(folder, filter='tar')
        else:
            tar.extractall(folder)
    with open(os.path.join(folder, 'channel.json'), encoding='utf-8') as f:
        channel = json.load(f)
    return folder, channel


def copy_tree(src, dst):
    count = 0
    for root, _, files in os.walk(src):
        for f in files:
            path = os.path.join(root, f)
            target = os.path.join(dst, os.path.relpath(path, src))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(path, target)
            count += 1
    return count


def write_mod_tree(stage, folder, channel):
    count = copy_tree(os.path.join(folder, 'repo'), stage)
    log(f'mod tree: {count} files of update channel version {channel["version"][:10]} '
        f'({channel["label"]}, commit {channel["commit"][:10]})')
    check_mod_tree(stage, 'the release tree')
    return channel['commit']


def _msgpack_str(text):
    data = text.encode('utf-8')
    if len(data) < 32:
        return bytes([0xa0 | len(data)]) + data
    if len(data) < 256:
        return b'\xd9' + bytes([len(data)]) + data
    return b'\xda' + struct.pack('>H', len(data)) + data


def write_history(stage, version, commit):
    """
    .pack/history.pack, the release history the updater page shows (Alasio HistoryObj:
    a msgpack list of [version, author, time, title, detail]). A package without
    --release-tree has no ledger of the update channel, it holds the one entry of this
    release: the updater shows the version instead of "local version unavailable".
    """
    when = int(subprocess.run(['git', 'show', '-s', '--format=%ct', commit], cwd=REPO_ROOT, check=True,
                              capture_output=True, text=True).stdout.strip())
    row = [f'v{version}', PRODUCT, when, f'{PRODUCT} v{version}', f'commit {commit[:10]}']
    data = b'\x91\x95' + b''.join(
        b'\xce' + struct.pack('>I', value) if isinstance(value, int) else _msgpack_str(value) for value in row)
    path = os.path.join(stage, '.pack', 'history.pack')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)
    log(f'.pack/history.pack: v{version}')


def write_deploy_config(stage, plat, auto_update):
    """
    Prefill config/deploy.yaml from the template: bundled python, loopback, port 22467.
    The template itself is a file of the mod tree and stays as it is (the updater would
    revert it).

    Args:
        auto_update (bool): Update.AutoUpdate, true for a release package only: an install
            converges to the latest release of the update channel at every start, a package
            of an unreleased commit would replace itself with it
    """
    python = './toolkit/python.exe' if plat == 'win' else './toolkit/bin/python3'
    with open(os.path.join(stage, 'config', 'deploy.template.yaml'), encoding='utf-8') as f:
        text = f.read()
    subs = [
        (r'(?m)^(  PythonExecutable:).*$', rf'\1 {python}'),
        (r'(?m)^(Backend:\n(?:  #.*\n)*  Host:).*$', rf'\1 {BACKEND_HOST}'),
        (r'(?m)^(  Port:) 22267$', rf'\1 {BACKEND_PORT}'),
        (r'(?m)^(  AutoUpdate:).*$', rf'\1 {"true" if auto_update else "false"}'),
    ]
    for pattern, repl in subs:
        text, n = re.subn(pattern, repl, text)
        if n != 1:
            raise SystemExit(f'deploy.template.yaml: pattern {pattern!r} matched {n} times')
    with open(os.path.join(stage, 'config', 'deploy.yaml'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    log(f'config/deploy.yaml: PythonExecutable={python} Backend={BACKEND_HOST}:{BACKEND_PORT} '
        f'AutoUpdate={auto_update}')


# ---------------------------------------------------------------------------
# python
# ---------------------------------------------------------------------------

def install_python(stage, triple, cache):
    name = f'cpython-{PBS_PYTHON}+{PBS_RELEASE}-{triple}-install_only_stripped.tar.gz'
    sums = download(f'{PBS_BASE}/SHA256SUMS', os.path.join(cache, f'pbs-{PBS_RELEASE}-SHA256SUMS'))
    expected = None
    with open(sums, encoding='utf-8') as f:
        for line in f:
            parts = line.split()
            if len(parts) == 2 and parts[1] == name:
                expected = parts[0]
    if not expected:
        raise SystemExit(f'{name} not listed in SHA256SUMS of {PBS_RELEASE}')
    archive = download(f'{PBS_BASE}/{name.replace("+", "%2B")}', os.path.join(cache, name))
    if sha256(archive) != expected:
        os.remove(archive)
        raise SystemExit(f'sha256 mismatch for {name}')
    toolkit = os.path.join(stage, 'toolkit')
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        with tarfile.open(archive) as tar:
            if sys.version_info >= (3, 12):
                tar.extractall(tmp, filter='tar')
            else:
                tar.extractall(tmp)
        os.replace(os.path.join(tmp, 'python'), toolkit)
    # the stdlib is marked externally managed; this interpreter is private to the package
    for root, _, files in os.walk(toolkit):
        if 'EXTERNALLY-MANAGED' in files:
            os.remove(os.path.join(root, 'EXTERNALLY-MANAGED'))
    log(f'toolkit: CPython {PBS_PYTHON} ({triple}, python-build-standalone {PBS_RELEASE})')
    return toolkit


def site_packages(toolkit, plat):
    if plat == 'win':
        return os.path.join(toolkit, 'Lib', 'site-packages')
    major_minor = '.'.join(PBS_PYTHON.split('.')[:2])
    return os.path.join(toolkit, 'lib', f'python{major_minor}', 'site-packages')


def install_requirements(stage, toolkit, plat, uv_platform, macos, wheel):
    target = site_packages(toolkit, plat)
    with open(os.path.join(REPO_ROOT, 'requirements.txt'), encoding='utf-8') as f:
        text = f.read()
    url = 'file:///' + os.path.abspath(wheel).replace('\\', '/').lstrip('/')
    text, n = re.subn(r'(?m)^alasio==\S+', f'alasio[mod] @ {url}', text)
    if n != 1:
        raise SystemExit('requirements.txt must pin alasio==<version> once')
    env = dict(os.environ)
    if macos:
        env['MACOSX_DEPLOYMENT_TARGET'] = macos
    with tempfile.TemporaryDirectory() as tmp:
        req = os.path.join(tmp, 'requirements.txt')
        with open(req, 'w', encoding='utf-8') as f:
            f.write(text)
        major_minor = '.'.join(PBS_PYTHON.split('.')[:2])
        run(['uv', 'pip', 'install', '-q', '--target', target, '--python-version', major_minor,
             '--python-platform', uv_platform, '--only-binary', ':all:', '--link-mode', 'copy', '-r', req], env=env)
    # uv writes console scripts into <target>/bin; they point at no interpreter of the package
    shutil.rmtree(os.path.join(target, 'bin'), ignore_errors=True)
    shutil.rmtree(os.path.join(target, 'Scripts'), ignore_errors=True)
    asar = os.path.join(target, 'alasio', 'deploy_data', 'webapp', 'app.asar')
    if not os.path.isfile(asar):
        raise SystemExit('The installed alasio has no webapp app.asar, was it built with --require-static?')
    return target


def cleanup_python(toolkit, plat):
    removed = 0
    for root, dirs, files in os.walk(toolkit, topdown=True):
        for d in list(dirs):
            if d == '__pycache__':
                shutil.rmtree(os.path.join(root, d))
                dirs.remove(d)
                removed += 1
        if plat == 'win':
            for f in files:
                if f.endswith('.pdb'):
                    os.remove(os.path.join(root, f))
                    removed += 1
    lib = os.path.join(toolkit, 'Lib') if plat == 'win' else os.path.join(
        toolkit, 'lib', 'python' + '.'.join(PBS_PYTHON.split('.')[:2]))
    for sub in ('test', 'idlelib/idle_test', 'tkinter/test', 'lib2to3/tests', 'unittest/test', 'ensurepip/_bundled'):
        path = os.path.join(lib, *sub.split('/'))
        if os.path.isdir(path):
            shutil.rmtree(path)
            removed += 1
    log(f'python cleanup: {removed} items removed')


# ---------------------------------------------------------------------------
# electron shell
# ---------------------------------------------------------------------------

def npm_cmd():
    return [shutil.which('npm.cmd') or shutil.which('npm') or 'npm']


def build_shell(stage, plat, arch, app_asar, work, wheel_info):
    """
    Package the Alasio webapp as AzurPromiliaCopilot with electron-builder (target dir),
    then put the exact app.asar of the wheel into it.
    """
    shell_dir = os.path.join(HERE, 'shell')
    builder = os.path.join(shell_dir, 'node_modules', '.bin',
                           'electron-builder.cmd' if os.name == 'nt' else 'electron-builder')
    asar_cli = os.path.join(shell_dir, 'node_modules', '.bin', 'asar.cmd' if os.name == 'nt' else 'asar')
    if not os.path.isfile(builder):
        run([*npm_cmd(), 'ci', '--no-audit', '--no-fund'], cwd=shell_dir)

    project = os.path.join(work, 'shell-project')
    shutil.rmtree(project, ignore_errors=True)
    app_dir = os.path.join(project, 'app')
    run([asar_cli, 'extract', app_asar, app_dir])
    # electron-builder only needs the manifest; the dependencies are bundled into dist/ by vite
    manifest_path = os.path.join(app_dir, 'package.json')
    with open(manifest_path, encoding='utf-8') as f:
        manifest = json.load(f)
    for key in ('dependencies', 'devDependencies', 'scripts', 'pnpm', 'engines'):
        manifest.pop(key, None)
    with open(manifest_path, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2)

    icons = os.path.join(HERE, 'branding', 'icons')
    output = os.path.join(project, 'release')
    config = {
        'appId': APP_ID,
        'productName': PRODUCT,
        'copyright': 'AzurPromiliaCopilot contributors; built on Alasio by LmeSzinc',
        'electronVersion': ELECTRON_VERSIONS[plat],
        'directories': {'output': output, 'buildResources': icons},
        'files': ['**/*'],
        'asar': True,
        'npmRebuild': False,
        'nodeGypRebuild': False,
        'electronLanguages': ELECTRON_LANGUAGES,
        'win': {'target': ['dir'], 'icon': os.path.join(icons, 'icon.ico'), 'signAndEditExecutable': True},
        'mac': {'target': ['dir'], 'icon': os.path.join(icons, 'icon.png'), 'identity': None,
                'category': 'public.app-category.utilities'},
        'linux': {'target': ['dir'], 'icon': os.path.join(icons, 'icon.png'), 'executableName': PRODUCT},
    }
    if os.environ.get('ELECTRON_MIRROR'):
        config['electronDownload'] = {'mirror': os.environ['ELECTRON_MIRROR']}
    cfg_path = os.path.join(project, 'electron-builder.json')
    with open(cfg_path, 'w', encoding='utf-8') as f:
        json.dump(config, f, indent=2)
    flag = {'win': '--win', 'linux': '--linux', 'mac': '--mac'}[plat]
    env = dict(os.environ)
    env['CSC_IDENTITY_AUTO_DISCOVERY'] = 'false'
    # projectDir is the extracted app itself (a package.json with no dependencies)
    run([builder, flag, 'dir', f'--{arch}', '--config', cfg_path, '--projectDir', app_dir,
         '--publish', 'never'], cwd=project, env=env)

    unpacked = [d for d in os.listdir(output) if os.path.isdir(os.path.join(output, d)) and
                (d.endswith('unpacked') or d.startswith('mac'))]
    if len(unpacked) != 1:
        raise SystemExit(f'Expected one unpacked dir in {output}, found {os.listdir(output)}')
    src = os.path.join(output, unpacked[0])
    for entry in os.listdir(src):
        dst = os.path.join(stage, entry)
        if os.path.exists(dst):
            raise SystemExit(f'Electron file {entry} collides with the mod tree')
        shutil.move(os.path.join(src, entry), dst)

    if plat == 'mac':
        resources = os.path.join(stage, f'{PRODUCT}.app', 'Contents', 'Resources')
        exe = os.path.join(stage, f'{PRODUCT}.app', 'Contents', 'MacOS', PRODUCT)
    else:
        resources = os.path.join(stage, 'resources')
        exe = os.path.join(stage, PRODUCT + ('.exe' if plat == 'win' else ''))
    if not os.path.isfile(exe):
        raise SystemExit(f'Electron executable not found: {exe}')
    # same bytes as alasio/deploy_data/webapp/app.asar, or the shell self-update reverts it
    shutil.copyfile(app_asar, os.path.join(resources, 'app.asar'))
    # default_app.asar: electron's fallback app; app-update.yml: electron-updater config, unused
    for leftover in ('default_app.asar', 'app-update.yml'):
        path = os.path.join(resources, leftover)
        if os.path.exists(path):
            os.remove(path)
    if os.path.isfile(os.path.join(stage, 'version')):
        os.remove(os.path.join(stage, 'version'))
    if plat == 'mac':
        # electron-builder skipped signing (identity null) and app.asar was swapped afterwards:
        # ad-hoc sign the whole bundle, apple silicon refuses to run unsigned code
        app = os.path.join(stage, f'{PRODUCT}.app')
        if shutil.which('codesign'):
            run(['codesign', '--force', '--deep', '--sign', '-', app])
            run(['codesign', '--verify', '--deep', '--strict', app])
        else:
            log('WARNING: codesign not available, the mac app is unsigned and will not start on apple silicon')
    log(f'shell: electron {ELECTRON_VERSIONS[plat]} {plat}-{arch} -> {os.path.relpath(exe, stage)}')
    return exe


# ---------------------------------------------------------------------------
# archive
# ---------------------------------------------------------------------------

def make_zip(src_dir, out_file):
    """
    Zip keeping unix modes and symlinks (macOS frameworks are symlink based).
    """
    base = os.path.dirname(src_dir)
    with zipfile.ZipFile(out_file, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, dirs, files in os.walk(src_dir):
            dirs.sort()
            entries = [os.path.join(root, d) for d in dirs if os.path.islink(os.path.join(root, d))]
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
            for d in dirs:
                path = os.path.join(root, d)
                info = zipfile.ZipInfo(os.path.relpath(path, base).replace(os.sep, '/') + '/')
                info.external_attr = (stat.S_IFDIR | 0o755) << 16 | 0x10
                z.writestr(info, b'')
            for f in sorted(files):
                entries.append(os.path.join(root, f))
            for path in entries:
                arc = os.path.relpath(path, base).replace(os.sep, '/')
                st = os.lstat(path)
                if stat.S_ISLNK(st.st_mode):
                    info = zipfile.ZipInfo(arc)
                    info.create_system = 3
                    info.external_attr = (stat.S_IFLNK | 0o777) << 16
                    z.writestr(info, os.readlink(path))
                else:
                    info = zipfile.ZipInfo.from_file(path, arc)
                    info.create_system = 3
                    info.external_attr = (stat.S_IFREG | (0o755 if st.st_mode & 0o111 else 0o644)) << 16
                    info.compress_type = zipfile.ZIP_DEFLATED
                    with open(path, 'rb') as fsrc, z.open(info, 'w') as fdst:
                        shutil.copyfileobj(fsrc, fdst, 1 << 20)


def make_archive(stage, out, stem, plat):
    if plat == 'linux':
        path = os.path.join(out, stem + '.tar.gz')
        with tarfile.open(path, 'w:gz', compresslevel=6) as tar:
            tar.add(stage, arcname=os.path.basename(stage))
    else:
        path = os.path.join(out, stem + '.zip')
        make_zip(stage, path)
    return path


def dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            p = os.path.join(root, f)
            if not os.path.islink(p):
                total += os.path.getsize(p)
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--platform', choices=['win', 'linux', 'mac'], required=True)
    parser.add_argument('--arch', choices=['x64', 'arm64'], required=True)
    parser.add_argument('--out', required=True, help='output directory (archive + staging folder)')
    parser.add_argument('--wheelhouse', default=os.path.join(HERE, '.build', 'wheelhouse'),
                        help='output of deploy/build_alasio.py (alasio wheel, app.asar, build-info.json)')
    parser.add_argument('--ref', default='HEAD', help='git ref of the mod tree to export, default HEAD')
    parser.add_argument('--release-tree', default=None,
                        help='release-tree.tar of deploy/build_packs.py: the mod tree of the update channel '
                             'with its ledger, used instead of --ref')
    parser.add_argument('--version', default=None, help='package version, default deploy/VERSION')
    parser.add_argument('--cache', default=os.path.join(HERE, '.build', 'cache'), help='download cache')
    parser.add_argument('--no-shell', action='store_true', help='skip the electron shell (headless package)')
    parser.add_argument('--no-archive', action='store_true', help='keep only the staging folder')
    args = parser.parse_args()

    key = (args.platform, args.arch)
    if key not in TARGETS:
        parser.error(f'unsupported target {args.platform}-{args.arch}')
    triple, uv_platform, macos = TARGETS[key]
    version = args.version or read_version()
    out = os.path.abspath(args.out)
    wheelhouse = os.path.abspath(args.wheelhouse)
    wheels = [f for f in os.listdir(wheelhouse) if f.startswith('alasio-') and f.endswith('.whl')]
    if len(wheels) != 1:
        raise SystemExit(f'Expected one alasio wheel in {wheelhouse}, found {wheels}')
    wheel = os.path.join(wheelhouse, wheels[0])
    with open(os.path.join(wheelhouse, 'build-info.json'), encoding='utf-8') as f:
        wheel_info = json.load(f)
    with zipfile.ZipFile(wheel) as z:
        asar_bytes = z.read('alasio/deploy_data/webapp/app.asar')
    stem = f'{PRODUCT}-{version}-{args.platform}-{args.arch}'
    work = os.path.join(out, f'.work-{args.platform}-{args.arch}')
    stage = os.path.join(work, PRODUCT)
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(stage)
    app_asar = os.path.join(work, 'app.asar')
    with open(app_asar, 'wb') as f:
        f.write(asar_bytes)

    host = host_target()
    if not args.no_shell and host[0] != args.platform and args.platform in ('win', 'mac'):
        log(f'WARNING: packaging a {args.platform} shell on {host[0]}: electron-builder may fail to brand it')

    channel = None
    if args.release_tree:
        tree, channel = unpack_release_tree(os.path.abspath(args.release_tree), work)
        if channel['release'] and channel['label'] != f'v{version}':
            raise SystemExit(f'the release tree is {channel["label"]}, the package is v{version}')
        commit = write_mod_tree(stage, tree, channel)
    else:
        commit = export_mod(stage, args.ref)
        write_history(stage, version, commit)
    write_deploy_config(stage, args.platform, auto_update=bool(channel and channel['release']))
    toolkit = install_python(stage, triple, os.path.abspath(args.cache))
    target = install_requirements(stage, toolkit, args.platform, uv_platform, macos, wheel)
    if channel:
        # the same files uv installed (the wheel of --wheelhouse, msgspecerror from PyPI), plus the
        # ledgers of the update channel in site-packages/.pack/<dist>
        count = copy_tree(os.path.join(tree, 'dep'), target)
        log(f'site-packages: {count} files of the update channel (pack deps and their ledgers)')
    cleanup_python(toolkit, args.platform)
    if not args.no_shell:
        build_shell(stage, args.platform, args.arch, app_asar, work, wheel_info)

    with open(os.path.join(stage, 'VERSION'), 'w', encoding='utf-8') as f:
        f.write(version + '\n')
    info = {
        'product': PRODUCT,
        'version': version,
        'platform': f'{args.platform}-{args.arch}',
        'apc_commit': commit,
        'update_channel': {'version': channel['version'], 'label': channel['label']} if channel else None,
        'alasio': wheel_info,
        'python': f'CPython {PBS_PYTHON} (python-build-standalone {PBS_RELEASE}, {triple})',
        'electron': None if args.no_shell else ELECTRON_VERSIONS[args.platform],
        'built_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
    }
    with open(os.path.join(stage, 'BUILD-INFO.json'), 'w', encoding='utf-8') as f:
        json.dump(info, f, indent=2)

    size = dir_size(stage)
    log(f'staged {stage}: {size / 1e6:.1f} MB')
    if args.no_archive:
        return
    archive = make_archive(stage, out, stem, args.platform)
    log(f'archive {archive}: {os.path.getsize(archive) / 1e6:.1f} MB')
    shutil.rmtree(work)


if __name__ == '__main__':
    main()
