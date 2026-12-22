"""What a dialog of the game says about the servers, server_notice() of module/exception.py and who reads it"""
import pytest
from alasio.testing.screenshot import image

from module.exception import GameMaintenanceError, GameNotRunningError, GameUpdateError, server_notice
from module.main import Scheduler
from tasks.base import rescue
from tasks.base.ui import UI


@pytest.mark.parametrize('text,cls', [
    ('服务器正在维护中，请星临者耐心等待', GameMaintenanceError),
    ('服务器维护中', GameMaintenanceError),
    ('登录服务器尚未准备完毕，请稍后尝试登录', GameMaintenanceError),
    ('サーバーメンテナンス中です。しばらくお待ちください。', GameMaintenanceError),
    ('サーバーはメンテナンス中です。', GameMaintenanceError),
    ('ログインサーバーの準備が完了していません。しばらくしてからお試しください。', GameMaintenanceError),
    ('检测到游戏更新，需要重启游戏完成更新', GameUpdateError),
    ('检测到游戏更新，请重启游戏完成更新', GameUpdateError),
    ('アップデートが見つかりました。アップデートを完了するにはゲームを再起動する必要があります。', GameUpdateError),
    ('ゲームの更新が検出されました。ゲームを再起動し更新を完了してください。', GameUpdateError),
    ('检查完成，请手动重启游戏，重启后将下载缺失资源', GameUpdateError),
    ('チェック完了。手動でゲームを再起動してください。再起動後、不足しているリソースをダウンロードします。',
     GameUpdateError),
    # Over: nothing to wait for
    ('系统维护更新完成，请重新登录', GameNotRunningError),
    ('システムメンテナンスが完了しました。再度ログインしてください。', GameNotRunningError),
    ('您已断开连接\n原因：1011', GameNotRunningError),
    ('接続が切断されました。\n原因：1011', GameNotRunningError),
])
def test_notice(text, cls):
    assert type(server_notice(text)) is cls


@pytest.mark.parametrize('text', [
    '', None, '是否确认关闭拍照界面?', '确定退出副本?', '需要更新454.82M的游戏资源',
    '网络连接失败，无法连接服务器，请检查网络',
    # Announcements
    '1月5日 06:00 停机维护公告', '维护补偿已发放',
    '亲爱的星临者：' + '服务器维护中我们将更新以下内容。' * 10,
])
def test_other_texts(text):
    assert server_notice(text) is None


@image('base/popup_confirm.webp')
def test_dialog_text(main: UI):
    assert main.dialog_text() == '是否确认关闭拍照界面?'


@image('base/popup_confirm.webp')
def test_rescue_does_not_close_it(main: UI, monkeypatch):
    monkeypatch.setattr(rescue, 'save_frame', lambda *args, **kwargs: '')
    monkeypatch.setattr(main, 'dialog_text', lambda: '您已断开连接原因：1011')
    main.rescue_reset(wait=0)
    with pytest.raises(GameNotRunningError):
        main.ui_rescue(known=True)
    assert not main.device.clicks


@image('base/popup_confirm.webp')
def test_a_stuck_task_was_cut_off(main: UI, monkeypatch):
    """The shop is run once more after a cut, not after it got stuck"""
    from types import SimpleNamespace

    from module.exception import GameStuckError

    class OneTask(Scheduler):
        def Shop(self):
            raise GameStuckError('Wait too long')

        def _save_error_log(self):
            pass

    def stuck(self):
        raise GameMaintenanceError('服务器维护中')

    called = []
    monkeypatch.setattr(UI, 'ui_rescue_main', stuck)
    monkeypatch.setattr('module.main.upstream.interruptable_sleep', lambda second: True)
    scheduler = OneTask('template')
    scheduler.__dict__['config'] = SimpleNamespace(task_call=called.append)
    scheduler.__dict__['device'] = SimpleNamespace(
        stuck_record_clear=lambda: None, click_record_clear=lambda: None)
    monkeypatch.setattr('tasks.base.ui.UI.__init__', lambda self, config, device: None)
    assert scheduler._run_task_once('Shop') is False
    assert isinstance(scheduler._task_error, GameMaintenanceError)
    assert called == ['RestartGame']
