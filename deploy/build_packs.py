"""
Build the update channel of APC with the pack server of Alasio.

    python deploy/build_packs.py [--alasio deploy/.build/alasio] [--wheelhouse deploy/.build/wheelhouse]
                                 [--out deploy/.build/packs] [--ref HEAD]

Output in --out:
    site/              the published tree, what the `packs` branch holds and
                       Update.mirrors points at (raw.githubusercontent.com):
                       packrepo/latest.pack, packrepo/<version>/full.pack,
                       packrepo/<version>/update_<old>.pack,
                       packdep/<dist>/<version>/full.pack, manifest.json
    release-tree.tar   the tree of the latest version as an updated install has it,
                       input of assemble.py --release-tree: repo/ (the mod tree and its
                       .pack ledger) and dep/ (alasio and msgspecerror as installed by
                       the pack channel, with their ledgers in .pack/<dist>)
    channel.json       the latest version, its release tag and the release line

The channel publishes releases, not commits. Every release tag v<deploy/VERSION> reachable
from --ref is one commit of a generated history, the release line: its tree is the mod tree
a package ships (assemble.shipped: development folders left out), its author, committer and
dates are fixed by the tag, so the same tags give the same commits on every run and a client
on an older release finds the update pack of its version. The version of a release is the
sha1 of its commit on the line, the updater shows it with the history of the line. --ref
itself is the last commit of the line; when it is not a release tag (a manual run on a
branch) it is labelled v<VERSION>+<sha>, its packages are not release packages and the
channel must not be published.

alasio is a pack dependency (mod_entry pack_deps): without help the pack server would fetch
alasio==<pin> from PyPI, the upstream release of that version, and the dependency channel
would replace APC's build in every install. The wheel of --wheelhouse (deploy/build_alasio.py)
is put into the wheel cache of the run under the name and hash an index page gives it, so the
pack server packs exactly that wheel; the run fails if the packed tree differs from it. A
rebuild of the same version (a new APC patch) reaches the installs through the index checksum
the tree records for alasio: the client validates its files against the new index and
replaces the ones that differ.

The pack server is a tool of the Alasio source tree: it reads the builtin .gitattributes of the
library checkout (env.ALASIO_ROOT), which an installed wheel does not have. It runs from --alasio,
the checkout deploy/build_alasio.py builds the wheel from (the pinned commit + APC patches).

Requirements: git, that checkout, a python with the dependencies of alasio[pack,backend] (e.g. the
wheel installed with those extras).
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from assemble import PRODUCT, VERSION_FILE, shipped  # noqa: E402

# Workspace of the pack server: pack/{Author}_{Repo}_{Branch}, Branch is the release line
AUTHOR = 'X-Zero-L'
REPO = 'AzurPromiliaCopilot'
BRANCH = 'release'
WORKSPACE = f'{AUTHOR}_{REPO}_{BRANCH}'
# Releases that get an update pack to the latest one; an older install rebuilds from the full pack
LOOKBACK_RELEASES = 10
# Author and committer of the release line, fixed so a release always gets the same version
IDENTITY = {'GIT_AUTHOR_NAME': PRODUCT, 'GIT_AUTHOR_EMAIL': 'apc-release@localhost',
            'GIT_COMMITTER_NAME': PRODUCT, 'GIT_COMMITTER_EMAIL': 'apc-release@localhost'}
MOD_ENTRY = 'module/config/_index/mod_entry.yaml'
# Releases before this one were published without deploy/VERSION. Their trees stay as they were: another tree is another
# version, and the installs of that release would find no update pack from theirs
VERSION_SHIPPED_SINCE = (0, 4, 15)


def log(msg):
    print(f'[build_packs] {msg}', flush=True)


def warn(msg):
    prefix = '::warning::' if os.environ.get('GITHUB_ACTIONS') else 'WARNING: '
    print(f'{prefix}{msg}', flush=True)


def git(*args, git_dir=None, env=None, stdin=None):
    cmd = ['git', '-c', 'commit.gpgsign=false', '-c', 'i18n.commitEncoding=UTF-8']
    if git_dir:
        cmd += ['--git-dir', git_dir]
    r = subprocess.run(cmd + list(args), cwd=REPO_ROOT, env=env, input=stdin, check=True,
                       capture_output=True)
    return r.stdout.decode('utf-8').strip()


def show(commit, path):
    """
    Returns:
        str | None: content of a file at a commit, None if the commit has no such file
    """
    try:
        return git('show', f'{commit}:{path}')
    except subprocess.CalledProcessError:
        return None


def release_list(ref):
    """
    The commits of the release line, oldest first.

    A release is a tag v<deploy/VERSION of the tagged commit> on a commit that is an Alasio
    mod (the tags of the older, non-Alasio APC are not), reachable from ref. ref itself is the
    last entry, a release when one of the tags points at it.

    Returns:
        list[dict]: {'commit', 'label', 'release'}
    """
    head = git('rev-parse', f'{ref}^{{commit}}')
    found = {}
    for tag in sorted(git('tag', '-l', 'v*', '--merged', head).split()):
        commit = git('rev-parse', f'{tag}^{{commit}}')
        version = show(commit, 'deploy/VERSION')
        if version is None or tag != f'v{version.strip()}' or show(commit, MOD_ENTRY) is None:
            continue
        found.setdefault(commit, tag)
    older = sorted((c for c in found if c != head), key=lambda c: (int(git('show', '-s', '--format=%ct', c)), found[c]))
    releases = [{'commit': c, 'label': found[c], 'release': True} for c in older]
    if head in found:
        releases.append({'commit': head, 'label': found[head], 'release': True})
    else:
        version = (show(head, 'deploy/VERSION') or '').strip()
        releases.append({'commit': head, 'label': f'v{version}+{head[:7]}', 'release': False})
    return releases


def ships_version(label):
    """
    Args:
        label (str): 'v0.4.15' or 'v0.4.15+1a2b3c4'

    Returns:
        bool: If the tree of this release holds deploy/VERSION
    """
    return tuple(int(n) for n in re.findall(r'\d+', label.split('+')[0])[:3]) >= VERSION_SHIPPED_SINCE


def shipped_tree(git_dir, commit, index, version_file=True):
    """
    Write the tree of the files a package ships of a commit.

    Returns:
        str: tree sha1
    """
    entries = []
    for line in git('ls-tree', '-r', '-z', '--full-tree', commit, git_dir=git_dir).split('\0'):
        if not line:
            continue
        meta, path = line.split('\t', 1)
        # submodules hold the files of another repo, the pack of the tree skips them too
        if meta.split()[1] == 'blob' and shipped(path) and (version_file or path != VERSION_FILE):
            entries.append(f'{meta}\t{path}')
    env = dict(os.environ, GIT_INDEX_FILE=index)
    if os.path.exists(index):
        os.remove(index)
    git('update-index', '-z', '--index-info', git_dir=git_dir, env=env,
        stdin=('\0'.join(entries) + '\0').encode('utf-8'))
    return git('write-tree', git_dir=git_dir, env=env)


def build_line(work, releases):
    """
    Commit the shipped tree of every release onto the release line, in a bare repo of its
    own: the pack server clones it, and finds no other branch or tag in it.

    Returns:
        str: path of the bare repo, its branch BRANCH is the release line
    """
    git_dir = os.path.join(work, 'line.git')
    shutil.rmtree(git_dir, ignore_errors=True)
    git('init', '-q', '--bare', git_dir)
    # the trees and the commits of the line are written into the new repo, the blobs are
    # borrowed from this one until the repack below copies them
    objects = os.path.join(REPO_ROOT, git('rev-parse', '--git-path', 'objects'))
    alternates = os.path.join(git_dir, 'objects', 'info', 'alternates')
    with open(alternates, 'w', encoding='utf-8') as f:
        f.write(os.path.abspath(objects) + '\n')
    parent = None
    with tempfile.TemporaryDirectory() as tmp:
        for rel in releases:
            tree = shipped_tree(git_dir, rel['commit'], os.path.join(tmp, 'index'), ships_version(rel['label']))
            # in UTC: the git reader of Alasio shifts a commit time by its timezone, the updater
            # page shows it in the timezone of the browser
            date = f'@{git("show", "-s", "--format=%ct", rel["commit"])} +0000'
            env = dict(os.environ, GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date, **IDENTITY)
            message = f'{PRODUCT} {rel["label"]}\n\ncommit {rel["commit"]}'
            args = ['commit-tree', tree, '-m', message] + (['-p', parent] if parent else [])
            parent = rel['version'] = git(*args, git_dir=git_dir, env=env)
    git('update-ref', f'refs/heads/{BRANCH}', parent, git_dir=git_dir)
    git('symbolic-ref', 'HEAD', f'refs/heads/{BRANCH}', git_dir=git_dir)
    # self-contained: the pure python git reader of the pack server does not follow alternates
    git('repack', '-a', '-d', '-q', git_dir=git_dir)
    os.remove(alternates)
    for rel in releases:
        log(f'{rel["version"]}  {rel["label"]:<24} commit {rel["commit"][:10]}')
    return git_dir


def pins(text):
    """
    Returns:
        dict[str, str]: {normalized name: pinned line} of a requirements.txt
    """
    out = {}
    for line in (text or '').splitlines():
        m = re.match(r'^([A-Za-z0-9_.\-]+)(\[[^\]]*\])?==', line)
        if m:
            out[re.sub(r'[-_.]+', '-', m.group(1)).lower()] = line.split('#', 1)[0].strip()
    return out


def check_requirements(releases, wheel_version):
    """
    The alasio pin of the latest release must be the version of the wheel: an other version
    would not find the wheel in the cache and be fetched from PyPI. Only the pack deps are
    installed by the channel, so a change of any other pin since the previous release is
    reported: installs updated through the channel keep their old packages.
    """
    import yaml
    latest = releases[-1]['commit']
    entry = yaml.safe_load(show(latest, MOD_ENTRY))
    names = entry['Update'].get('pack_deps', ['alasio', 'msgspecerror'])
    pack_deps = {re.sub(r'[-_.]+', '-', name).lower() for name in names}
    target = pins(show(latest, 'requirements.txt'))
    pin = target.get('alasio', '')
    if pin.split(';')[0].split('==')[-1].strip() != wheel_version:
        raise SystemExit(f'requirements.txt pins "{pin}" but the wheel is alasio {wheel_version}')
    if len(releases) < 2:
        return
    previous = releases[-2]
    old = pins(show(previous['commit'], 'requirements.txt'))
    changed = sorted(name for name in set(old) | set(target)
                     if name not in pack_deps and old.get(name) != target.get(name))
    if changed:
        diff = ', '.join(f'{old.get(n, "(none)")} -> {target.get(n, "(removed)")}' for n in changed)
        warn(f'requirements changed since {previous["label"]}: {diff}. The channel only updates '
             f'{", ".join(sorted(pack_deps))}: installs updated from it keep their old packages, '
             f'a release that needs the new ones needs a new package download')


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def seed_wheel(workspace, wheel, version):
    """
    Put the APC alasio wheel into the wheel cache of the run, with the snapshot of an index
    page that lists it: the fetcher of the pack server reads the snapshot instead of PyPI and
    keeps a cached wheel whose hash matches its link.
    """
    name = os.path.basename(wheel)
    cache = os.path.join(workspace, '.wheel_cache', 'alasio', version)
    os.makedirs(cache)
    shutil.copyfile(wheel, os.path.join(cache, name))
    with open(os.path.join(cache, 'index.html'), 'w', encoding='utf-8', newline='\n') as f:
        f.write('<!DOCTYPE html>\n<html><body>\n'
                f'<a href="{name}#sha256={sha256(wheel)}">{name}</a>\n'
                '</body></html>\n')


def write_config(root, line_git):
    folder = os.path.join(root, 'config')
    os.makedirs(folder)
    with open(os.path.join(folder, 'apc.yaml'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(f"""Repo:
  Remote: {json.dumps(line_git)}
  Author: {AUTHOR}
  Repo: {REPO}
  Branch: {BRANCH}
Lookback:
  MaxCommitCount: {LOOKBACK_RELEASES}
  MaxCommitDay: 0
  Parent: parent-0
""")


def check_alasio_pack(workspace, wheel):
    """
    The alasio the dependency channel installs (the .dep export of the run, unpacked from
    packdep/alasio/<version>/full.pack) must be the wheel, file by file.
    """
    dep = os.path.join(workspace, '.dep')
    count = 0
    with zipfile.ZipFile(wheel) as z:
        for info in z.infolist():
            if info.is_dir() or '.dist-info/' in info.filename:
                continue
            path = os.path.join(dep, *info.filename.split('/'))
            try:
                with open(path, 'rb') as f:
                    same = f.read() == z.read(info)
            except FileNotFoundError:
                same = False
            if not same:
                raise SystemExit(f'packdep alasio is not the wheel of --wheelhouse: {info.filename} differs')
            count += 1
    log(f'packdep alasio == {os.path.basename(wheel)} ({count} files)')


def collect_site(workspace, site, label):
    """
    Copy the files the run publishes (manifest.json lists them) into site/. manifest.json also gets the label of the
    release: the updater knows a version as a commit only, module/gui/update_watch.py reads the number there.
    """
    shutil.rmtree(site, ignore_errors=True)
    with open(os.path.join(workspace, 'manifest.json'), encoding='utf-8') as f:
        manifest = json.load(f)
    size = 0
    for rel in manifest['files'] + ['manifest.json']:
        dst = os.path.join(site, *rel.split('/'))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(os.path.join(workspace, *rel.split('/')), dst)
        size += os.path.getsize(dst)
    with open(os.path.join(site, 'manifest.json'), 'w', encoding='utf-8') as f:
        json.dump({**manifest, 'label': label}, f, indent=2)
    # served as plain files if the branch is also published with GitHub Pages
    open(os.path.join(site, '.nojekyll'), 'w').close()
    with open(os.path.join(site, 'README.md'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(f'# {PRODUCT} update packs\n\n'
                'Generated by deploy/build_packs.py for the in-app updater (Update.mirrors), '
                'replaced on every release. Do not edit.\n')
    log(f'site: {len(manifest["files"])} files, {size / 1e6:.1f} MB, latest {manifest["version"]}')
    return manifest


def write_release_tree(workspace, out):
    """
    repo/ = .repo minus the files assemble.py writes itself (config/deploy.yaml from the
    template, resources/app.asar with the shell), dep/ = .dep.
    """
    path = os.path.join(out, 'release-tree.tar')

    def skip_own(info):
        rel = info.name.split('/', 1)[1] if '/' in info.name else ''
        own = rel == 'config/deploy.yaml' or rel == 'resources' or rel.startswith('resources/')
        return None if own else info

    with tarfile.open(path, 'w') as tar:
        tar.add(os.path.join(workspace, '.repo'), arcname='repo', filter=skip_own)
        tar.add(os.path.join(workspace, '.dep'), arcname='dep')
        tar.add(os.path.join(out, 'channel.json'), arcname='channel.json')
    log(f'release tree: {path} ({os.path.getsize(path) / 1e6:.1f} MB)')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--wheelhouse', default=os.path.join(HERE, '.build', 'wheelhouse'),
                        help='output of deploy/build_alasio.py, the alasio wheel the channel serves')
    parser.add_argument('--alasio', default=os.path.join(HERE, '.build', 'alasio'),
                        help='Alasio checkout the pack server runs from, the --work folder of deploy/build_alasio.py')
    parser.add_argument('--out', default=os.path.join(HERE, '.build', 'packs'), help='output directory')
    parser.add_argument('--work', default=os.path.join(HERE, '.build', 'packs-work'),
                        help='run directory of the pack server, recreated on every run')
    parser.add_argument('--ref', default='HEAD', help='latest version of the channel, default HEAD')
    args = parser.parse_args()

    wheelhouse = os.path.abspath(args.wheelhouse)
    wheels = [f for f in os.listdir(wheelhouse) if f.startswith('alasio-') and f.endswith('.whl')]
    if len(wheels) != 1:
        raise SystemExit(f'Expected one alasio wheel in {wheelhouse}, found {wheels}')
    wheel = os.path.join(wheelhouse, wheels[0])
    wheel_version = wheels[0].split('-')[1]
    alasio = os.path.abspath(args.alasio)
    if not os.path.isfile(os.path.join(alasio, '.gitattributes')) or not os.path.isfile(
            os.path.join(alasio, 'alasio', 'deploy_dev', 'pack_server', 'main.py')):
        raise SystemExit(f'{alasio} is not an Alasio checkout, run deploy/build_alasio.py first')
    out = os.path.abspath(args.out)
    work = os.path.abspath(args.work)
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    os.makedirs(out, exist_ok=True)

    releases = release_list(args.ref)
    check_requirements(releases, wheel_version)
    line_git = build_line(work, releases)
    latest = releases[-1]

    root = os.path.join(work, 'run')
    workspace = os.path.join(root, 'pack', WORKSPACE)
    write_config(root, line_git)
    seed_wheel(workspace, wheel, wheel_version)
    log(f'+ PYTHONPATH={alasio} {sys.executable} -m alasio.deploy_dev.pack_server.main --root {root}')
    env = {k: v for k, v in os.environ.items() if not k.startswith('PYTHON')}
    env['PYTHONPATH'] = alasio
    subprocess.run([sys.executable, '-m', 'alasio.deploy_dev.pack_server.main', '--root', root],
                   cwd=root, env=env, check=True)
    check_alasio_pack(workspace, wheel)

    manifest = collect_site(workspace, os.path.join(out, 'site'), latest['label'])
    if manifest['version'] != latest['version']:
        raise SystemExit(f'latest.pack is {manifest["version"]}, the release line ends at {latest["version"]}')
    summary = {
        'version': latest['version'],
        'label': latest['label'],
        'commit': latest['commit'],
        'release': latest['release'],
        'line': [{'version': r['version'], 'label': r['label'], 'commit': r['commit']} for r in releases],
    }
    with open(os.path.join(out, 'channel.json'), 'w', encoding='utf-8') as f:
        json.dump(summary, f, indent=2)
    write_release_tree(workspace, out)
    if not latest['release']:
        warn(f'{latest["label"]} is not a release tag: a test channel, do not publish it')
    log(f'channel {latest["label"]} = {latest["version"]}')


if __name__ == '__main__':
    main()
