import json
import os
import subprocess

from deploy import build_packs


def git(*args, env=None):
    return subprocess.run(['git', *args], check=True, capture_output=True, text=True, env=env).stdout.strip()


def commit(repo, files, date):
    for path, text in files.items():
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'w', encoding='utf-8') as f:
            f.write(text)
    env = dict(os.environ, GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date, GIT_AUTHOR_NAME='dev',
               GIT_AUTHOR_EMAIL='dev@localhost', GIT_COMMITTER_NAME='dev', GIT_COMMITTER_EMAIL='dev@localhost')
    git('-C', repo, 'add', '-A')
    git('-C', repo, '-c', 'commit.gpgsign=false', 'commit', '-q', '-m', date, env=env)
    return git('-C', repo, 'rev-parse', 'HEAD')


def test_release_line(tmp_path, monkeypatch):
    repo = str(tmp_path / 'repo')
    git('init', '-q', repo)
    # a tag of the APC before Alasio: no mod entry, not a release of the channel
    commit(repo, {'deploy/VERSION': '0.2.0\n', 'README.md': 'legacy'}, '2026-01-01T00:00:00+08:00')
    git('-C', repo, 'tag', 'v0.2.0')
    commit(repo, {'deploy/VERSION': '0.3.0\n', 'module/config/_index/mod_entry.yaml': 'Mod: {name: apc}\n',
                  'gui.py': '', 'tests/test_x.py': '', 'collection/x.webp': 'x'}, '2026-02-01T00:00:00+08:00')
    git('-C', repo, 'tag', 'v0.3.0')
    commit(repo, {'deploy/VERSION': '0.3.1\n', 'gui.py': 'print()'}, '2026-03-01T00:00:00+08:00')
    git('-C', repo, 'tag', 'v0.3.1')
    # a tag that is not v<deploy/VERSION> is not a release either
    git('-C', repo, 'tag', 'v9')
    head = commit(repo, {'gui.py': 'print(1)'}, '2026-04-01T00:00:00+08:00')
    monkeypatch.setattr(build_packs, 'REPO_ROOT', repo)

    releases = build_packs.release_list('HEAD')
    assert [(r['label'], r['release']) for r in releases] == [
        ('v0.3.0', True), ('v0.3.1', True), (f'v0.3.1+{head[:7]}', False)]
    os.makedirs(tmp_path / 'a')
    line = build_packs.build_line(str(tmp_path / 'a'), releases)
    assert git('--git-dir', line, 'ls-tree', '-r', '--name-only', 'release').split() == [
        'README.md', 'gui.py', 'module/config/_index/mod_entry.yaml']

    # the next run, here of the release v0.3.1, gives the releases the versions they had:
    # an install of v0.3.0 finds the update pack of its version
    again = build_packs.release_list('v0.3.1')
    os.makedirs(tmp_path / 'b')
    build_packs.build_line(str(tmp_path / 'b'), again)
    assert [r['version'] for r in again] == [r['version'] for r in releases[:2]]


def test_version_file_is_shipped(tmp_path, monkeypatch):
    # apc_version() of an install reads it; the releases before 0.4.15 keep the trees they were published with
    repo = str(tmp_path / 'repo')
    git('init', '-q', repo)
    for version, day in (('0.4.14', 1), ('0.4.15', 2), ('0.5.0', 3)):
        commit(repo, {'deploy/VERSION': f'{version}\n', 'deploy/x.py': '', 'gui.py': version,
                      'module/config/_index/mod_entry.yaml': 'Mod: {name: apc}\n'}, f'2026-05-0{day}T00:00:00+08:00')
        git('-C', repo, 'tag', f'v{version}')
    monkeypatch.setattr(build_packs, 'REPO_ROOT', repo)
    releases = build_packs.release_list('HEAD')
    line = build_packs.build_line(str(tmp_path), releases)
    files = [git('--git-dir', line, 'ls-tree', '-r', '--name-only', r['version']).split() for r in releases]
    assert [f.count('deploy/VERSION') for f in files] == [0, 1, 1]
    assert not any('deploy/x.py' in f for f in files)


def test_manifest_names_the_release(tmp_path):
    workspace, site = tmp_path / 'workspace', tmp_path / 'site'
    workspace.mkdir()
    workspace.joinpath('manifest.json').write_text('{"version": "abc", "files": ["latest.pack"]}')
    workspace.joinpath('latest.pack').write_text('x')
    build_packs.collect_site(str(workspace), str(site), 'v0.4.15')
    manifest = json.loads(site.joinpath('manifest.json').read_text())
    assert (manifest['version'], manifest['label']) == ('abc', 'v0.4.15')
