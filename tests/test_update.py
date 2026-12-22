import io
import json

import pytest
from alasio.ext import env
from alasio.ext.path import PathStr

from module import update
from module.explain import EXPLAIN, UPDATE_FIRST, explain
from module.gui import update_watch
from module.gui.update_watch import UpdateWatch
from module.update import newer_version, save_newest, version_tuple

COMMIT = 'a' * 40


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(env, 'PROJECT_ROOT', PathStr.new(str(tmp_path)))
    monkeypatch.setattr(update, 'apc_version', lambda: '0.4.9')
    tmp_path.joinpath('config').mkdir()
    return tmp_path


def test_version_tuple():
    assert version_tuple('v0.4.15') == version_tuple('0.4.15') == (0, 4, 15)
    assert version_tuple('v0.4.15+1a2b3c4') == version_tuple('') == version_tuple(None) == ()


def test_newer_version(root, monkeypatch):
    assert newer_version() == ''
    save_newest('0.4.10')
    assert newer_version() == '0.4.10'
    # After the update the old file says nothing
    monkeypatch.setattr(update, 'apc_version', lambda: '0.4.10')
    assert newer_version() == ''
    monkeypatch.setattr(update, 'apc_version', lambda: '')
    assert newer_version() == ''
    root.joinpath('config/update.json').write_text('[]')
    assert newer_version() == ''


def test_failure_says_update_first(root):
    before = explain('stuck').step()
    save_newest('0.4.10')
    for key in UPDATE_FIRST:
        entry = explain(key)
        assert entry.step('zh-CN').startswith('先更新到 0.4.10 再试')
        assert entry.step('en-US').startswith('Update to 0.4.10 and try again')
        assert entry.title() == EXPLAIN[key].title()
    # What an update can not fix keeps its own step
    assert explain('no_device') is EXPLAIN['no_device']
    assert explain('maintenance') is EXPLAIN['maintenance']
    assert before == EXPLAIN['stuck'].step()


@pytest.fixture
def server(root, monkeypatch):
    """The update server, its manifest.json can be changed"""
    answers = {'version': COMMIT, 'label': 'v0.4.10', 'asked': []}

    def urlopen(url, timeout):
        answers['asked'].append(url)
        if answers.get('down'):
            raise OSError('no network')
        return io.BytesIO(json.dumps({k: answers[k] for k in ('version', 'label') if k in answers}).encode())

    monkeypatch.setattr(update_watch.urllib.request, 'urlopen', urlopen)
    monkeypatch.setattr(update_watch, 'mirror_urls', lambda: ['https://example.org/packs/packrepo'])
    monkeypatch.setattr(update_watch, 'updater_version', lambda: COMMIT)
    return answers


def test_watch_asks_once(server):
    watch = UpdateWatch()
    assert watch.look() and watch.look()
    assert server['asked'] == ['https://example.org/packs/manifest.json']
    assert newer_version() == '0.4.10'


@pytest.mark.parametrize('change', [
    {'down': True}, {'version': 'b' * 40}, {'label': 'v0.4.10+1a2b3c4'}, {'label': None}])
def test_watch_without_an_answer(server, change):
    server.update(change)
    assert not UpdateWatch().look()
    assert newer_version() == ''


def test_watch_without_an_update(server, monkeypatch):
    monkeypatch.setattr(update_watch, 'updater_version', lambda: '')
    assert UpdateWatch().look()
    assert not server['asked']


def test_updater_state():
    from alasio.backend.topic.update import UpdateInfo, UpdateSource
    source = UpdateSource()
    source.on_event(('apc', UpdateInfo(state='uptodate', current_version=COMMIT, latest_version=COMMIT)))
    assert update_watch.updater_version() == ''
    source.on_event(('apc', UpdateInfo(state='available', current_version='b' * 40, latest_version=COMMIT)))
    assert update_watch.updater_version() == COMMIT
    source.on_event(('apc', None))
    assert update_watch.updater_version() == ''


def test_mirrors_of_the_mod():
    urls = update_watch.mirror_urls()
    assert urls and all(url.endswith('/packrepo') for url in urls)
