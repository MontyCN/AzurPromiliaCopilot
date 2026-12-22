"""The feedback pack holds what a report needs and nothing private. The UID and the keys here are made up."""
import io
import zipfile
from urllib.parse import parse_qs, urlparse

import pytest

from module.config.config import Config
from module.exception import GameStuckError
from module.history import DayHistory
from tasks.tool.feedback import ERROR_ZIPS, FeedbackPack

NUMBER = '1' + '0' * 10
PUSH_KEY = 'player-push-key'


@pytest.fixture
def pack(tmp_path, monkeypatch):
    """The names in the pack of a config that has logs and errors, and all its text"""
    import module.history
    import module.pause
    from module.config.config_file import ConfigFile

    # The side files of the config are in the folder of the test
    file = lambda config, name, version=1, folder=None: ConfigFile(config, name, version, folder=str(tmp_path))  # noqa: E731
    monkeypatch.setattr(module.history, 'ConfigFile', file)
    monkeypatch.setattr(module.pause, 'ConfigFile', file)
    config = Config('template', task='FeedbackPack')
    config.cross_set('Notify', 'Notify', 'Channel', 'bark')
    config.cross_set('Notify', 'Notify', 'Key', PUSH_KEY)
    config.cross_set('Device', 'Emulator', 'Serial', '192.168.77.5:5555')
    config.cross_set('KiboCatch', 'KiboCatch', 'Mode', 'farm')
    DayHistory(config).task_done('Abyss', False, GameStuckError('Wait too long'))

    (tmp_path / 'log/error').mkdir(parents=True)
    for hour in range(ERROR_ZIPS + 1):
        with zipfile.ZipFile(tmp_path / f'log/error/2026-12-22_0{hour}-00-00-000000_template.zip', 'w') as error:
            error.writestr('log.txt', f'48ms UID:{NUMBER}\nstuck')
            error.writestr('1.webp', b'image')
            error.writestr('../evil.txt', 'x')
    with zipfile.ZipFile(tmp_path / 'log/error/2026-12-22_09-00-00-000000_other.zip', 'w') as error:
        error.writestr('log.txt', 'of another config')
    (tmp_path / 'log/2026-12-22_template.txt').write_text(f'today UID:{NUMBER} {PUSH_KEY}\n', encoding='utf-8')

    buffer = io.BytesIO()
    tool = FeedbackPack(config)
    names = tool.write(buffer, tmp_path)
    with zipfile.ZipFile(buffer) as z:
        content = '\n'.join(z.read(n).decode() for n in names if n.endswith('.txt'))
    return tool, names, content


def test_content(pack):
    _, names, content = pack
    assert names[0] == 'info.txt'
    assert '2026-12-22_template.txt' in names
    errors = {n.split('/')[1] for n in names if n.startswith('error/')}
    # The newest ones of this config
    assert len(errors) == ERROR_ZIPS and not any('_00-' in n or 'other' in n for n in errors)
    assert '运行模式: 定点刷种' in content
    assert '日渡尘影 (Abyss): 今天失败 1 / 1 次，卡在一个画面不动了' in content


def test_nothing_private(pack):
    _, names, content = pack
    assert 'UID:***' in content
    for private in (NUMBER, PUSH_KEY, '192.168.77.5'):
        assert private not in content
    assert not any('evil' in n for n in names)


def test_issue_form(pack):
    tool, _, _ = pack
    query = parse_qs(urlparse(tool.issue_url('zh-CN')).query)
    assert query['template'] == ['bug_report_cn.yaml']
    assert 'android' in query['device'][0]
    assert '日渡尘影' in query['others'][0]
